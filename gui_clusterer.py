# -*- coding: utf-8 -*-
"""
=====================================================================
  SEO-QUERY-CLUSTERER — CustomTkinter UI + AI Assistant
  Поддержка OpenRouter (бесплатные модели) и NVIDIA NIM (1-2 потока)
  Всплывающие подсказки (Tooltips), индикация событий и расчет ETA

  Разработчик: Pavel Rylou
=====================================================================
"""

import os
import sys
import json
import multiprocessing

# Защита от дублирования процессов и окон в собранном PyInstaller .exe на Windows
if getattr(sys, 'frozen', False):
    os.environ["LOKY_MAX_CPU_COUNT"] = "1"
    os.environ["JOBLIB_MULTIPROCESSING"] = "0"
    os.environ["JOBLIB_START_METHOD"] = "threading"

import time
import queue
import calendar as _calendar_mod
import datetime
import threading
import webbrowser
from collections import OrderedDict, Counter, defaultdict, deque

import pandas as pd
import customtkinter as ctk
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import group_queries as G
import ai_engine as AI
import search_console as SC
import webmaster_index as WM

VERSION = "1.20.0"

def get_base_dir():
    """Папка с ресурсами (логотип, иконка). У собранного .exe это временная папка
    распаковки PyInstaller — оттуда только ЧИТАЕМ."""
    if getattr(sys, 'frozen', False):
        return getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_user_dir():
    """Папка, куда сохранять результаты. Для .exe — папка рядом с самим .exe.

    ВАЖНО: раньше рабочей папкой становился _MEIPASS, и диалог сохранения по
    умолчанию предлагал временную папку PyInstaller — её стирает при выходе,
    и выгрузка просто исчезала."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = get_base_dir()
USER_DIR = get_user_dir()
try:
    os.chdir(USER_DIR)
except Exception:
    pass

# Настройки проверки индексации по архиву Вебмастера (путь к последнему
# использованному компактному индексу и дата отсечки) — рядом с программой,
# как search_console_config.json и ai_config.json, никаких скрытых папок.
WEBMASTER_CONFIG_FILE = os.path.join(USER_DIR, "webmaster_index_config.json")

# Настройка глобальной темы CustomTkinter
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


# =====================================================================
#  КЛАСС ВСПЛЫВАЮЩИХ ПОДСКАЗОК (TOOLTIPS)
# =====================================================================
class CTkToolTip:
    """Всплывающая подсказка в темном стиле при наведении курсора мыши."""
    def __init__(self, widget, text, delay_ms=350):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.tip_window = None
        self.after_id = None

        self.widget.bind("<Enter>", self._on_enter, add="+")
        self.widget.bind("<Leave>", self._on_leave, add="+")
        self.widget.bind("<ButtonPress>", self._on_leave, add="+")
        # Если виджет умирает при показанной подсказке, на экране оставался
        # висящий чёрный прямоугольник, а отложенный _show падал с TclError
        self.widget.bind("<Destroy>", self._on_leave, add="+")

    def _on_enter(self, event=None):
        self._cancel()
        self.after_id = self.widget.after(self.delay_ms, self._show)

    def _on_leave(self, event=None):
        self._cancel()
        self._hide()

    def _cancel(self):
        if self.after_id:
            try:
                self.widget.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None

    def _show(self):
        if not self.text or self.tip_window:
            return
        # Окно могли закрыть за те 350 мс, что подсказка ждала показа
        try:
            if not self.widget.winfo_exists():
                return
        except Exception:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6

        self.tip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        tw.attributes("-topmost", True)

        frame = tk.Frame(
            tw,
            background="#1c1c1c",
            highlightbackground="#444444",
            highlightthickness=1,
            padx=9,
            pady=5
        )
        frame.pack()
        lbl = tk.Label(
            frame,
            text=self.text,
            background="#1c1c1c",
            foreground="#f0f0f0",
            font=("Segoe UI", 9),
            justify="left",
            wraplength=380
        )
        lbl.pack()

    def _hide(self):
        if self.tip_window:
            try:
                self.tip_window.destroy()
            except Exception:
                pass
            self.tip_window = None


# =====================================================================
#  МИНИ-КАЛЕНДАРЬ ДЛЯ ВЫБОРА ДАТЫ ОТСЕЧКИ (без сторонних библиотек —
#  tkcalendar добавил бы новую зависимость в сборку .exe)
# =====================================================================
class SimpleCalendarPopup(tk.Toplevel):
    """Маленькое всплывающее окно с сеткой дней месяца. По клику на день
    вызывает on_pick(datetime.date) и закрывается. Не привязан к конкретной
    задаче — пригодится для любого будущего поля с датой, не только для
    проверки индексации."""
    def __init__(self, parent, initial_date, on_pick):
        super().__init__(parent)
        self.on_pick = on_pick
        self.title("Выбор даты")
        self.resizable(False, False)
        self.configure(bg="#1c1c1c")
        self.transient(parent)
        self.grab_set()
        # Закрытие крестиком должно возвращать захват родителю так же, как и
        # выбор даты, иначе окно индексации молча перестаёт быть модальным
        self.protocol("WM_DELETE_WINDOW", self._close)

        d = initial_date or datetime.date.today()
        self.cur_year = d.year
        self.cur_month = d.month

        self.header_var = tk.StringVar()
        nav = tk.Frame(self, bg="#1c1c1c")
        nav.pack(fill="x", padx=6, pady=(6, 2))
        tk.Button(nav, text="◀", command=self._prev_month, bg="#333333", fg="white",
                  activebackground="#444444", relief="flat", width=3).pack(side="left")
        tk.Label(nav, textvariable=self.header_var, bg="#1c1c1c", fg="white",
                 font=("Segoe UI", 10, "bold"), width=18).pack(side="left", expand=True)
        tk.Button(nav, text="▶", command=self._next_month, bg="#333333", fg="white",
                  activebackground="#444444", relief="flat", width=3).pack(side="left")

        self.grid_frame = tk.Frame(self, bg="#1c1c1c")
        self.grid_frame.pack(padx=6, pady=(2, 8))

        self._render()

    def _prev_month(self):
        self.cur_month -= 1
        if self.cur_month < 1:
            self.cur_month = 12
            self.cur_year -= 1
        self._render()

    def _next_month(self):
        self.cur_month += 1
        if self.cur_month > 12:
            self.cur_month = 1
            self.cur_year += 1
        self._render()

    def _render(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()

        months_ru = ["", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
                     "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
        self.header_var.set(f"{months_ru[self.cur_month]} {self.cur_year}")

        for i, wd in enumerate(["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]):
            tk.Label(self.grid_frame, text=wd, bg="#1c1c1c", fg="#999999",
                     font=("Segoe UI", 9), width=4).grid(row=0, column=i, padx=1, pady=1)

        weeks = _calendar_mod.monthcalendar(self.cur_year, self.cur_month)
        today = datetime.date.today()
        for r, week in enumerate(weeks, start=1):
            for c, day in enumerate(week):
                if day == 0:
                    continue
                is_today = (day == today.day and self.cur_month == today.month
                            and self.cur_year == today.year)
                btn = tk.Button(
                    self.grid_frame, text=str(day), width=4,
                    bg="#2b6cb0" if is_today else "#333333", fg="white",
                    activebackground="#444444", relief="flat",
                    command=lambda d=day: self._pick(d)
                )
                btn.grid(row=r, column=c, padx=1, pady=1)

    def _pick(self, day):
        picked = datetime.date(self.cur_year, self.cur_month, day)
        self._close()
        self.on_pick(picked)

    def _close(self):
        """Закрыть календарь и ВЕРНУТЬ модальность родительскому окну.

        В Tk захват (grab) один на всё приложение и не складывается в стек:
        наш grab_set() отбирал его у окна индексации, а grab_release() просто
        отпускал — родитель оставался немодальным. После выбора даты можно
        было кликнуть в главное окно и открыть ВТОРОЕ окно индексации, а с ним
        и второй фоновый поток, пишущий в тот же webmaster_index."""
        parent = self.master
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        try:
            if parent is not None and parent.winfo_exists():
                parent.grab_set()
        except Exception:
            pass


def format_size(num_bytes):
    """Преобразует размер в байтах в человекочитаемый вид."""
    for unit in ['Б', 'КБ', 'МБ', 'ГБ']:
        if abs(num_bytes) < 1024.0:
            return f"{num_bytes:3.1f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} ТБ"


def _read_plain_lines(path):
    """Простое построчное чтение текстового файла (список запросов).

    ВАЖЕН ПОРЯДОК И errors. Раньше перебор шёл ("utf-8-sig", "utf-8", "cp1251")
    и КАЖДАЯ попытка была с errors="ignore" — то есть первая же не могла упасть.
    Файл в cp1251 (обычное «Сохранить как… Текст» из русского Excel или Блокнота)
    декодировался как utf-8 с выбрасыванием «плохих» байтов: кириллица исчезала,
    оставались цифры и латиница. Проверено на трёх запросах — читалась ОДНА
    строка «2024», и программа честно писала «Успешно».
    Теперь сначала строгие попытки, а терпимая — только последняя.
    """
    for enc, errs in (("utf-8-sig", "strict"), ("cp1251", "strict"), ("utf-8", "ignore")):
        try:
            with open(path, "r", encoding=enc, errors=errs) as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            if lines:
                return lines
        except (UnicodeDecodeError, LookupError):
            continue
        except Exception:
            continue
    return []


def read_file_table(path):
    """Как read_file_queries, но возвращает DataFrame с колонкой 'query' И
    остальными колонками файла (url, просмотры...), чтобы их можно было
    протащить до экспорта. Если разобрать таблицу не вышло — вернёт только тексты."""
    ext = os.path.splitext(path)[1].lower()
    TARGET_COLS = ("query", "запрос", "запросы", "ключ", "фраза", "title", "название",
                   "заголовок", "имя", "name", "видео", "текст", "text")

    def _coerce_numeric(df):
        """Приводит к числам колонки, пришедшие текстом: «1 234», «1 234» (nbsp),
        «12,5». Без этого такие колонки остаются object: их не суммируют при
        объединении дубликатов, они не попадают ни в Σ-колонки, ни в динамику,
        ни в долю трафика. Колонку трогаем только если ВСЯ она разбирается в число."""
        for c in df.columns:
            if c == "query" or pd.api.types.is_numeric_dtype(df[c]):
                continue
            ser = df[c]
            # На pandas 3 строки читаются как StringDtype, на pandas 2 — как object.
            # Проверяем через "не число и не дата", чтобы работало в обеих версиях.
            if pd.api.types.is_datetime64_any_dtype(ser) or pd.api.types.is_bool_dtype(ser):
                continue
            txt = (ser.astype(str)
                      .str.replace("\u00a0", "", regex=False)   # неразрывный пробел
                      .str.replace("\u202f", "", regex=False)   # узкий неразрывный
                      .str.replace(" ", "", regex=False)
                      .str.replace(",", ".", regex=False)
                      .str.strip())
            conv = pd.to_numeric(txt, errors="coerce")
            # пустые/nan в исходнике не считаем провалом разбора
            # v1.17.3: одна ячейка «N/A» / «#Н/Д» / «нет» на 2 млн строк
            # раньше выбрасывала ВСЮ колонку трафика из расчётов (не число).
            # Теперь такие значения считаются пустыми, как и «nan»/«-».
            was_blank = ser.isna() | (ser.astype(str).str.strip().str.lower().isin(
                ["", "nan", "none", "null", "-", "—", "–", "n/a", "na", "#n/a",
                 "#н/д", "н/д", "нет", "нет данных"]))
            if (conv.notna() | was_blank).all() and conv.notna().any():
                df[c] = conv
        return df

    def _prep(raw):
        col = next((c for c in raw.columns if str(c).strip().lower() in TARGET_COLS), None)
        if col is None:
            if len(raw.columns) > 1:
                col = raw.columns[1] if "url" in str(raw.columns[0]).lower() else raw.columns[0]
            else:
                col = raw.columns[0]
        df = raw.rename(columns={col: "query"})
        df["query"] = df["query"].astype(str).str.strip()
        df = df[(df["query"] != "") & (df["query"].str.lower() != "nan")]
        df = _coerce_numeric(df)
        # 'query' первой колонкой, остальные — как есть
        cols = ["query"] + [c for c in df.columns if c != "query"]
        return df[cols].reset_index(drop=True)

    def _looks_parsed(raw):
        """Разбор считаем удачным, если колонок больше одной ИЛИ найдена целевая
        колонка с текстом запроса.

        ВАЖНО: раньше условие было len(raw.columns) >= 1, а разделители перебирались
        начиная с запятой. На файле с «;» (а это ровно то, что отдаёт русский Excel)
        разбор запятой ВСЕГДА «удавался» — получалась одна колонка, где в тексте
        запроса сидели все цифры и URL. Метрики при этом терялись целиком."""
        if not len(raw) or not len(raw.columns):
            return False
        if len(raw.columns) > 1:
            return True
        return str(raw.columns[0]).strip().lower() in TARGET_COLS

    try:
        if ext in (".xlsx", ".xls"):
            return _prep(pd.read_excel(path))
        # .txt — это список строк, а не таблица. Через read_csv первая строка уходила
        # в заголовок, а сниффер разделителя ещё и резал строки по пробелам.
        if ext == ".txt":
            return pd.DataFrame({"query": _read_plain_lines(path)})
        best = None
        for enc in ("utf-8-sig", "utf-8", "cp1251", "latin1"):
            for sep in (";", ",", "\t"):
                try:
                    raw = pd.read_csv(path, encoding=enc, sep=sep, on_bad_lines="skip")
                except Exception:
                    continue
                if _looks_parsed(raw):
                    return _prep(raw)
                if best is None and len(raw) and len(raw.columns):
                    best = raw       # запасной вариант, если ни один разделитель не подошёл
        if best is not None:
            return _prep(best)
    except Exception:
        pass
    # запасной путь: простой список строк
    return pd.DataFrame({"query": read_file_queries(path)})


def read_file_queries(path):
    """Считывает список запросов/заголовков из одного файла (.xlsx, .xls, .csv, .txt)."""
    ext = os.path.splitext(path)[1].lower()
    TARGET_COLS = ("query", "запрос", "запросы", "ключ", "фраза", "title", "название",
                   "заголовок", "имя", "name", "видео", "текст", "text")
    if ext in (".xlsx", ".xls"):
        raw = pd.read_excel(path)
        col = next((c for c in raw.columns if str(c).strip().lower() in TARGET_COLS), raw.columns[0])
        queries = raw[col].dropna().astype(str).str.strip()
        return queries[queries != ""].tolist()
    elif ext == ".txt":
        # список строк, а не таблица — см. комментарий в read_file_table
        lines = _read_plain_lines(path)
        if lines:
            return lines
        raise ValueError(f"Пустой файл: {path}")
    else:
        for enc in ("utf-8-sig", "utf-8", "cp1251", "latin1"):
            for sep in (",", ";", "\t", None):
                try:
                    raw = pd.read_csv(path, encoding=enc, sep=sep, engine="c" if sep else "python", on_bad_lines="skip")
                    col = next((c for c in raw.columns if str(c).strip().lower() in TARGET_COLS), None)
                    if col is not None:
                        queries = raw[col].dropna().astype(str).str.strip()
                        return queries[queries != ""].tolist()
                    if len(raw.columns) > 1:
                        chosen = raw.columns[1] if "url" in str(raw.columns[0]).lower() else raw.columns[0]
                        queries = raw[chosen].dropna().astype(str).str.strip()
                        return queries[queries != ""].tolist()
                except Exception:
                    continue
        # Тот же порядок, что в _read_plain_lines: строгие попытки первыми,
        # иначе cp1251 молча читался как utf-8 с потерей кириллицы
        for enc, errs in (("utf-8-sig", "strict"), ("cp1251", "strict"), ("utf-8", "ignore")):
            try:
                with open(path, "r", encoding=enc, errors=errs) as f:
                    queries = [line.strip() for line in f if line.strip()]
                if queries:
                    return queries
            except Exception:
                continue
    raise ValueError(f"Не удалось распознать формат файла: {path}")


# =====================================================================
#  ГЛАВНОЕ ОКНО ПРИЛОЖЕНИЯ
# =====================================================================
class QueryClustererApp(ctk.CTk):
    @staticmethod
    def _icon_path():
        # Останавливаемся на первом же найденном файле — без break более
        # поздний файл в этом же переборе переопределял бы уже найденную иконку.
        for icon_name in ("app_icon.ico", "app_icon.png", "logo.png"):
            p = os.path.join(BASE_DIR, icon_name)
            if os.path.exists(p):
                return p
        return None

    def _apply_window_icon(self, win):
        """Ставит иконку приложения на переданное окно — главное или дочерний
        Toplevel (окно индексации, календарь и т.п.). Без явной установки
        Toplevel получает стандартную иконку Tk — иконка главного окна на
        дочерние окна в Tk сама не переходит.

        У CTkToplevel на Windows есть особенность: сразу после создания
        окно иногда сбрасывает иконку обратно на стандартную (внутренняя
        перерисовка окна у customtkinter) — переустанавливаем её ещё раз
        с небольшой задержкой, для главного окна это не нужно."""
        path = self._icon_path()
        if not path:
            return

        def _set():
            try:
                if not win.winfo_exists():
                    return
                if path.endswith(".ico"):
                    win.iconbitmap(path)
                else:
                    icon = tk.PhotoImage(file=path)
                    win._app_icon_ref = icon  # держим ссылку от сборщика мусора
                    win.iconphoto(False, icon)
            except Exception:
                pass

        _set()
        if win is not self:
            try:
                win.after(200, _set)
            except Exception:
                pass

    def __init__(self):
        super().__init__()

        self.title("SEO-Query-Clusterer + AI помощь")
        self.geometry("1140x860")
        self.minsize(1000, 750)

        # Очередь для потокобезопасного обновления GUI
        self.msg_queue = queue.Queue()

        # Иконка окна — на главном окне и на всех дочерних Toplevel
        # (окно индексации, календарь и т.д.), иначе у них была бы стандартная иконка Tk.
        self._apply_window_icon(self)

        # Верхняя панель заголовка
        self.header_frame = ctk.CTkFrame(self, height=52, fg_color="#181818", corner_radius=0)
        self.header_frame.pack(fill="x", padx=0, pady=(0, 2))

        header_inner = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        header_inner.pack(fill="x", padx=16, pady=8)

        # Опциональный логотип
        self.app_logo_ctk = None
        logo_img_path = os.path.join(BASE_DIR, "logo.png")
        if os.path.exists(logo_img_path):
            try:
                from PIL import Image
                pil_img = Image.open(logo_img_path)
                aspect = pil_img.width / pil_img.height
                target_h = 26
                target_w = int(target_h * aspect)
                self.app_logo_ctk = ctk.CTkImage(
                    light_image=pil_img,
                    dark_image=pil_img,
                    size=(target_w, target_h)
                )
                self.lbl_logo = ctk.CTkLabel(header_inner, image=self.app_logo_ctk, text="")
                self.lbl_logo.pack(side="left", padx=(0, 12))
            except Exception:
                pass

        self.lbl_app_title = ctk.CTkLabel(
            header_inner,
            text="SEO-Query-Clusterer + AI помощь",
            font=ctk.CTkFont(family="Segoe UI", size=17, weight="bold"),
            text_color="#ffffff"
        )
        self.lbl_app_title.pack(side="left", padx=(0, 10))

        self.lbl_app_badge = ctk.CTkLabel(
            header_inner,
            text=f"v{VERSION}",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            fg_color="#1f538d",
            text_color="#ffffff",
            corner_radius=6,
            padx=8,
            pady=2
        )
        self.lbl_app_badge.pack(side="left")

        self.lbl_app_sub = ctk.CTkLabel(
            header_inner,
            text="Группировка семантического ядра, умный разбор и разметка видео-интентов",
            font=ctk.CTkFont(size=12),
            text_color="#888888"
        )
        self.lbl_app_sub.pack(side="right", padx=(10, 0))

        # Нижняя статусная панель — паковать ДО расширяющегося tabview (side="bottom",
        # но пакуется первой из "фиксированных" полос), иначе на некоторых вкладках
        # tabview с fill="both"+expand=True может не оставить ей места.
        self.statusbar_frame = ctk.CTkFrame(self, height=28, corner_radius=0, fg_color="#161616")
        self.statusbar_frame.pack(fill="x", side="bottom")
        self.lbl_status = ctk.CTkLabel(
            self.statusbar_frame,
            text="SEO-Query-Clusterer готов к работе.",
            font=ctk.CTkFont(size=12),
            text_color="#888888"
        )
        self.lbl_status.pack(side="left", padx=15, pady=2)

        self.lbl_author = ctk.CTkLabel(
            self.statusbar_frame,
            text="Разработчик: Pavel Rylou",
            font=ctk.CTkFont(size=11),
            text_color="#666666"
        )
        self.lbl_author.pack(side="right", padx=15, pady=2)

        # Опциональный баннер над вкладками (показывается только если рядом с программой
        # лежит banner.png — без файла ничего не меняется).
        self.app_banner_ctk = None
        banner_img_path = os.path.join(BASE_DIR, "banner.png")
        if os.path.exists(banner_img_path):
            try:
                from PIL import Image
                pil_img = Image.open(banner_img_path)
                aspect = pil_img.width / pil_img.height
                target_h = 52
                target_w = int(target_h * aspect)
                self.app_banner_ctk = ctk.CTkImage(
                    light_image=pil_img,
                    dark_image=pil_img,
                    size=(target_w, target_h)
                )
                self.banner_frame = ctk.CTkFrame(self, height=68, corner_radius=0, fg_color="#141414")
                self.banner_frame.pack(fill="x", padx=0, pady=(0, 2))
                self.lbl_banner = ctk.CTkLabel(self.banner_frame, image=self.app_banner_ctk, text="")
                self.lbl_banner.pack(side="left", padx=(16, 0), pady=8)
            except Exception:
                pass

        # Данные состояния
        self.files_data = OrderedDict()  # path -> list of queries
        self.files_tables = OrderedDict()  # path -> DataFrame (query + url/просмотры)
        self.files_meta = OrderedDict()  # path -> dict(name, size, count, status)
        self.df_in = None                # объединенный DataFrame
        self.struct = OrderedDict()      # рубрика -> OrderedDict(подрубрика -> [запросы])
        self.examples = {}               # (рубрика, подрубрика) -> пример
        self.intents_map = {}            # query -> intent
        self.current_rub = None
        self.current_sub = None
        self.trend_mode = "all"          # "all" | "fallen" | "grown" | "zero" | "flat" | "awake"
        self._sums_cache = {}            # кэш сумм по подрубрикам, сбрасывается при любой правке
        self.show_mau = False            # показывать оценку MAU вместо просмотров
        self.mau_coef = G.MAU_COEF       # коэффициент пересчёта, правится в настройках
        self.selected_target_col = None  # колонка целевого периода (например visits_july)
        self.selected_base_col = None    # колонка базового периода (например visits_may)
        self.tree_sort_col = "cnt"       # активная колонка сортировки дерева ("#0", "cnt", "m0".."mN", "dyn")
        self.tree_sort_reverse = True    # True: по убыванию (▼), False: по возрастанию (▲)
        self.query_sort_col = None       # активная колонка сортировки правого списка ("query", "intent", "q0".."qN", "url")
        self.query_sort_reverse = False  # True: по убыванию (▼), False: по возрастанию (▲)
        self._current_raw_queries = []   # кэш сырого списка запросов для быстрой сортировки в памяти
        # Эти атрибуты создавались только в build_struct, то есть после первой
        # кластеризации. До неё любое обращение к ним падало и гасилось голым
        # except — кнопки «работали» вхолостую. Задаём пустые значения сразу.
        self.metric_cols = []            # названия колонок метрик (месяцы) из файла
        self.query_metrics = {}          # запрос -> список значений метрик
        self.query_counts = {}           # название -> сколько видео с ним (только повторяющиеся)
        self.query_url = {}              # запрос -> ссылка
        self.source_out = None           # исходная таблица от движка
        self.sc_frames = {}              # данные поисковых консолей
        self._queries_total_in_view = 0  # сколько запросов в текущем списке (для меню)
        self.is_clustering = False
        self.is_exporting = False
        self.is_loading_files = False    # идёт фоновое чтение выбранных файлов
        self.is_session_io = False       # идёт сохранение/загрузка сессии кластеризации
        self.ai_cancel_event = None
        self.webmaster_index = None      # url_norm -> {"status", "last_access", "http_code"} — после «🌐 Индексация»
        self.webmaster_cutoff_date = None    # datetime.date — «видел ли робот после этой даты»
        self.webmaster_index_meta = {}       # путь к файлу, когда загружен, сколько строк — для статуса
        # Маркеры тематик (окно «🔤 Маркеры тематик»): последний расчёт держим
        # здесь, чтобы повторное открытие окна не пересчитывало 2 млн названий
        self.markers_result = None
        self.is_computing_markers = False
        self.is_loading_wm = False       # идёт чтение/запись кэша базы Вебмастера (v1.17.4)
        self._markers_win = None

        # Загрузка настроек ИИ
        self.ai_config = AI.load_ai_config()

        # Стилизация ttk.Treeview
        self._setup_ttk_dark_styles()

        # Вкладки приложения с увеличенной и контрастной панелью переключения
        self.tabview = ctk.CTkTabview(
            self,
            segmented_button_fg_color="#181818",
            segmented_button_selected_color="#1f538d",
            segmented_button_selected_hover_color="#14375e",
            segmented_button_unselected_color="#292929",
            segmented_button_unselected_hover_color="#383838"
        )
        self.tabview.pack(fill="both", expand=True, padx=15, pady=(4, 10))

        # Увеличенный, четкий шрифт и высота кнопок вкладок
        self.tabview._segmented_button.configure(
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            height=44
        )

        self.tab_load = self.tabview.add("1. Загрузка данных 📁")
        self.tab_results = self.tabview.add("2. Результаты и экспорт 📊")
        self.tab_settings = self.tabview.add("3. Настройки ⚙️")

        self.setup_load_tab()
        self.setup_results_tab()
        self.setup_settings_tab()

        # Перехватчик клавиатуры Windows
        self.patch_russian_keyboard()

        # Регулярный опрос очереди
        self._poll_queue()
        # v1.17.3: перехват закрытия окна крестиком (см. _on_main_close)
        self.protocol("WM_DELETE_WINDOW", self._on_main_close)

    def _busy_operations(self):
        """Названия фоновых операций, которые идут прямо сейчас."""
        names = []
        for attr, title in (
                ("is_clustering", "кластеризация"),
                ("is_exporting", "экспорт в файл"),
                ("is_session_io", "сохранение/загрузка сессии"),
                ("is_loading_files", "чтение файлов"),
                ("is_computing_markers", "расчёт маркеров тематик"),
                ("is_loading_wm", "чтение базы Вебмастера"),
                ("is_fetching_sc", "выгрузка из поисковых консолей")):
            if getattr(self, attr, False):
                names.append(title)
        return names

    def _on_main_close(self):
        """Закрытие главного окна крестиком. Фоновые потоки у нас daemon, и
        интерпретатор прибивает их мгновенно: если в этот момент писался
        XLSX/CSV/сессия или кэш Вебмастера, на диске оставался битый или
        недописанный файл. Теперь, если что-то идёт, сначала спрашиваем."""
        busy = self._busy_operations()
        if busy:
            ok = messagebox.askyesno(
                "Закрыть программу?",
                "Сейчас выполняется: " + ", ".join(busy) + ".\n\n"
                "Если закрыть программу, операция прервётся, а файл, который "
                "в этот момент записывался, может остаться повреждённым.\n\n"
                "Всё равно закрыть?")
            if not ok:
                return
        self.destroy()

    def _poll_queue(self):
        """Регулярный опрос очереди для безопасного обновления UI из потоков.

        ВАЖНО: перезапуск опроса стоит в finally, а обработка КАЖДОГО сообщения
        обёрнута в свой try. Раньше строка self.after(...) стояла вне try, и любая
        ошибка внутри обработчика навсегда останавливала опрос очереди: окно
        оставалось живым, но фоновые потоки больше не могли достучаться до
        интерфейса (вечное «Выполняется кластеризация...»).
        """
        try:
            while True:
                item = self.msg_queue.get_nowait()
                try:
                    action = item[0]
                    if action == "log":
                        self._append_log_text(item[1])
                    elif action == "cluster_success":
                        self._on_clustering_success(item[1], item[2], item[3] if len(item) > 3 else None)
                    elif action == "cluster_failed":
                        self._on_clustering_failed(item[1])
                    elif action == "file_loaded_success":
                        self._on_file_loaded_success(*item[1])
                    elif action == "file_loaded_error":
                        self._on_file_loaded_error(*item[1])
                    elif action == "all_files_loaded":
                        self._on_all_files_loaded()
                    elif action == "status_text":
                        self.set_status_text(item[1])
                except Exception as exc:
                    # Не даём одной ошибке убить весь обмен с потоками
                    try:
                        self._append_log_text(f"\n[!] Внутренняя ошибка обработки «{item[0]}»: {exc}")
                    except Exception:
                        pass
        except queue.Empty:
            pass
        except Exception:
            pass
        finally:
            try:
                self.after(40, self._poll_queue)
            except Exception:
                pass

    def _setup_ttk_dark_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Dark.Treeview",
            background="#2b2b2b",
            foreground="#f0f0f0",
            fieldbackground="#2b2b2b",
            rowheight=26,
            font=("Segoe UI", 10),
            borderwidth=0
        )
        style.map(
            "Dark.Treeview",
            background=[("selected", "#1f538d")],
            foreground=[("selected", "#ffffff")]
        )
        style.configure(
            "Dark.Treeview.Heading",
            background="#1f1f1f",
            foreground="#e0e0e0",
            font=("Segoe UI", 10, "bold"),
            borderwidth=0,
            relief="flat"
        )
        style.map(
            "Dark.Treeview.Heading",
            background=[("active", "#2a2a2a")],
            foreground=[("active", "#ffffff")]
        )

    def patch_russian_keyboard(self):
        self.bind_all("<Control-KeyPress>", self._global_ctrl_handler)

    def _global_ctrl_handler(self, event):
        if event.keycode == 67:
            return self._copy_selection(event)
        elif event.keycode == 86:
            return self._paste_to_widget(event)
        elif event.keycode == 88:
            return self._cut_from_widget(event)
        elif event.keycode == 65:
            return self._select_all_in_widget(event)

    def _get_inner_text_widget(self):
        """Настоящий виджет под обёрткой CustomTkinter.

        ВАЖНО: раньше здесь было getattr(widget, '_textbox', widget) — то есть
        учитывался только CTkTextbox. У CTkEntry внутренний виджет называется
        _entry, а фокус вообще приходит уже на внутренний tk.Entry, который не
        понимает index("sel.first"). Из-за этого Ctrl+C/V/X/A в русской раскладке
        молча не работали ни в одном поле ввода и ни в одной таблице."""
        widget = self.focus_get()
        if widget is None:
            return None
        for attr in ("_entry", "_textbox"):
            inner = getattr(widget, attr, None)
            if inner is not None:
                return inner
        return widget

    def _copy_selection(self, event=None):
        w = self._get_inner_text_widget()
        if w is None:
            return "break"
        # Таблицы копируются своей логикой (строки целиком, с заголовком)
        if isinstance(w, ttk.Treeview):
            try:
                if w is getattr(self, "query_tree", None):
                    self.copy_query_selection()
            except Exception:
                pass
            return "break"
        text = ""
        try:
            if isinstance(w, tk.Text):
                text = w.get("sel.first", "sel.last")
            elif isinstance(w, tk.Entry):
                if w.selection_present():
                    text = w.selection_get()
        except Exception:
            text = ""
        if text:
            try:
                self.clipboard_clear()
                self.clipboard_append(text)
            except Exception:
                pass
        return "break"

    def _paste_to_widget(self, event=None):
        try:
            self._get_inner_text_widget().event_generate("<<Paste>>")
        except Exception:
            pass
        return "break"

    def _cut_from_widget(self, event=None):
        try:
            self._get_inner_text_widget().event_generate("<<Cut>>")
        except Exception:
            pass
        return "break"

    def _select_all_in_widget(self, event=None):
        w = self._get_inner_text_widget()
        if w is None:
            return "break"
        try:
            if isinstance(w, tk.Text):
                w.tag_add("sel", "1.0", "end")
            elif isinstance(w, tk.Entry):
                w.select_range(0, "end")
                w.icursor("end")
            elif isinstance(w, ttk.Treeview):
                w.selection_set(w.get_children(""))
        except Exception:
            try:
                w.event_generate("<<SelectAll>>")
            except Exception:
                pass
        return "break"

    def set_status_text(self, text):
        self.lbl_status.configure(text=text)

    # =================================================================
    #  ВКЛАДКА 1: Загрузка данных
    # =================================================================
    def setup_load_tab(self):
        # 1. Карточка файлов
        self.frame_files_ctrl = ctk.CTkFrame(self.tab_load)
        self.frame_files_ctrl.pack(fill="x", padx=10, pady=(10, 5))

        lbl_top = ctk.CTkLabel(
            self.frame_files_ctrl,
            text="1. Выбор входных файлов для объединения и дедупликации",
            font=ctk.CTkFont(size=15, weight="bold")
        )
        lbl_top.pack(anchor="w", padx=12, pady=(10, 5))

        btn_row = ctk.CTkFrame(self.frame_files_ctrl, fg_color="transparent")
        btn_row.pack(fill="x", padx=12, pady=(0, 10))

        self.btn_add_files = ctk.CTkButton(
            btn_row, text="➕ Добавить файлы…",
            fg_color="#1f538d", hover_color="#14375e",
            command=self.pick_files, height=34
        )
        self.btn_add_files.pack(side="left", padx=(0, 8))
        CTkToolTip(self.btn_add_files, "Выбрать один или несколько файлов .xlsx, .xls, .csv, .txt для кластеризации.")

        self.btn_add_dir = ctk.CTkButton(
            btn_row, text="📁 Добавить папку…",
            fg_color="#17a2b8", hover_color="#138496",
            command=self.pick_folder, height=34
        )
        self.btn_add_dir.pack(side="left", padx=8)
        CTkToolTip(self.btn_add_dir, "Рекурсивно просканировать папку и загрузить все найденные таблицы и списки запросов.")

        self.btn_del_files = ctk.CTkButton(
            btn_row, text="✕ Удалить выбранные",
            fg_color="#444444", hover_color="#555555",
            command=self.remove_selected_files, height=34
        )
        self.btn_del_files.pack(side="left", padx=8)
        CTkToolTip(self.btn_del_files, "Удалить выделенные файлы из списка загрузки.")

        self.btn_clear_files = ctk.CTkButton(
            btn_row, text="🗑 Очистить всё",
            fg_color="#dc3545", hover_color="#c82333",
            command=self.clear_all_files, height=34
        )
        self.btn_clear_files.pack(side="left", padx=8)
        CTkToolTip(self.btn_clear_files, "Очистить весь список файлов и сбросить загруженный датасет.")

        # 2. Таблица файлов
        self.frame_tree = ctk.CTkFrame(self.tab_load)
        self.frame_tree.pack(fill="both", expand=True, padx=10, pady=5)

        tree_scroll = ttk.Scrollbar(self.frame_tree, orient="vertical")
        self.file_tree = ttk.Treeview(
            self.frame_tree,
            style="Dark.Treeview",
            columns=("name", "size", "count", "status", "path"),
            show="headings",
            selectmode="extended",
            yscrollcommand=tree_scroll.set
        )
        tree_scroll.config(command=self.file_tree.yview)
        tree_scroll.pack(side="right", fill="y")
        self.file_tree.pack(fill="both", expand=True)

        self.file_tree.heading("name", text="Имя файла")
        self.file_tree.heading("size", text="Размер")
        self.file_tree.heading("count", text="Строк в файле")
        self.file_tree.heading("status", text="Статус")
        self.file_tree.heading("path", text="Полный путь")

        self.file_tree.column("name", width=260, minwidth=180)
        self.file_tree.column("size", width=90, minwidth=70, anchor="center")
        self.file_tree.column("count", width=120, minwidth=90, anchor="center")
        self.file_tree.column("status", width=130, minwidth=100, anchor="center")
        self.file_tree.column("path", width=340, minwidth=200)

        # 3. Сводка и кнопка запуска
        self.frame_launch = ctk.CTkFrame(self.tab_load)
        self.frame_launch.pack(fill="x", padx=10, pady=5)

        self.lbl_dataset_info = ctk.CTkLabel(
            self.frame_launch,
            text="Файлы не выбраны. Добавьте файлы через кнопки выше.",
            font=ctk.CTkFont(size=13),
            text_color="#aaaaaa",
            justify="left"
        )
        self.lbl_dataset_info.pack(anchor="w", padx=12, pady=(10, 8))

        self.btn_run = ctk.CTkButton(
            self.frame_launch,
            text="▶  Кластеризовать",
            fg_color="#28a745", hover_color="#218838",
            font=ctk.CTkFont(size=15, weight="bold"),
            height=44,
            command=self.start_clustering,
            state="disabled"
        )
        self.btn_run.pack(fill="x", padx=12, pady=(0, 10))
        CTkToolTip(self.btn_run, "Запустить двухуровневую кластеризацию (правила + LSA/эмбеддинги) по всем загруженным файлам.")

        self.lbl_task = ctk.CTkLabel(
            self.frame_launch,
            text="Задача: Ожидание запуска...",
            font=ctk.CTkFont(weight="bold", size=12),
            text_color="#17a2b8"
        )
        self.lbl_task.pack(anchor="w", padx=12, pady=(0, 2))

        self.progress_bar = ctk.CTkProgressBar(self.frame_launch, height=18)
        self.progress_bar.pack(fill="x", padx=12, pady=(0, 10))
        self.progress_bar.set(0)

        # 4. Консоль логов
        self.frame_log = ctk.CTkFrame(self.tab_load)
        self.frame_log.pack(fill="x", padx=10, pady=(5, 10))

        lbl_log_title = ctk.CTkLabel(
            self.frame_log,
            text="Журнал выполнения:",
            font=ctk.CTkFont(size=13, weight="bold")
        )
        lbl_log_title.pack(anchor="w", padx=12, pady=(8, 2))

        self.console = ctk.CTkTextbox(
            self.frame_log,
            wrap="word",
            font=ctk.CTkFont(family="Consolas", size=12),
            height=130
        )
        self.console.pack(fill="x", padx=12, pady=(0, 10))
        self.console.insert("0.0", "--- Журнал SEO-Query-Clusterer ---\n")
        self.console.configure(state="disabled")

    def log_message(self, msg):
        self.msg_queue.put(("log", str(msg)))

    def _append_log_text(self, msg):
        scroll_pos = self.console.yview()
        is_at_bottom = scroll_pos[1] >= 0.98
        self.console.configure(state="normal")
        self.console.insert("end", str(msg) + "\n")
        self.console.configure(state="disabled")
        if is_at_bottom:
            self.console.yview("end")

    def pick_files(self):
        self.set_status_text("Открытие диалога выбора файлов...")
        paths = filedialog.askopenfilenames(
            title="Выберите файлы с запросами",
            filetypes=[
                ("Таблицы и списки", "*.xlsx *.xls *.csv *.txt"),
                ("Все файлы", "*.*")
            ]
        )
        if paths:
            self.load_files_async(list(paths))

    def pick_folder(self):
        self.set_status_text("Открытие диалога выбора папки...")
        dir_path = filedialog.askdirectory(title="Выберите папку с файлами")
        if dir_path:
            paths = []
            for root, _, files in os.walk(dir_path):
                for f in files:
                    if os.path.splitext(f)[1].lower() in (".xlsx", ".xls", ".csv", ".txt"):
                        paths.append(os.path.join(root, f))
            if paths:
                self.load_files_async(paths)
            else:
                messagebox.showinfo("Поиск файлов", "В выбранной папке не найдено файлов .xlsx, .xls, .csv или .txt.")

    def load_files_async(self, paths):
        new_paths = [p for p in paths if p not in self.files_data]
        if not new_paths:
            return

        self.is_loading_files = True
        self.lbl_task.configure(text=f"Задача: Чтение файлов ({len(new_paths)} шт.)...")
        self.progress_bar.configure(mode="indeterminate")
        self.progress_bar.start()

        def worker():
            for i, p in enumerate(new_paths, 1):
                name = os.path.basename(p)
                try:
                    self.msg_queue.put(("status_text", f"Чтение ({i}/{len(new_paths)}): {name} ..."))
                    size = os.path.getsize(p) if os.path.exists(p) else 0
                    size_str = format_size(size)
                    tbl = read_file_table(p)
                    qs = tbl["query"].tolist()
                    self.files_tables[p] = tbl
                    self.msg_queue.put(("file_loaded_success", (p, name, size_str, len(qs), qs)))
                except Exception as e:
                    self.msg_queue.put(("file_loaded_error", (p, name, str(e))))

            self.msg_queue.put(("all_files_loaded",))

        threading.Thread(target=worker, daemon=True).start()

    def _on_file_loaded_success(self, path, name, size_str, count, queries):
        self.files_data[path] = queries
        self.files_meta[path] = {
            "name": name, "size": size_str, "count": count, "status": "Успешно"
        }
        item_id = self.file_tree.insert(
            "", "end",
            values=(name, size_str, f"{count:,}".replace(",", " "), "Успешно", path)
        )
        self.file_tree.set(item_id, column="path", value=path)

    def _on_file_loaded_error(self, path, name, err):
        self.file_tree.insert(
            "", "end",
            values=(name, "-", "0", f"Ошибка: {err[:30]}", path)
        )
        self._append_log_text(f"[ОШИБКА ЧТЕНИЯ] {name}: {err}")

    def _on_all_files_loaded(self):
        self.is_loading_files = False
        # Если пользователь всё-таки успел запустить кластеризацию (например,
        # файлы дочитывались, пока шёл выбор параметров), не трогаем ни полосу
        # прогресса, ни подпись задачи и НЕ пересобираем датасет: rebuild_dataset
        # заменяет self.df_in — прямо под уже работающим расчётом, — и заодно
        # разблокирует кнопку «Кластеризовать», хотя расчёт ещё идёт.
        if self.is_clustering:
            self.set_status_text("Файлы дочитаны; будут учтены при следующем запуске кластеризации.")
            return
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")
        self.progress_bar.set(0)
        self.lbl_task.configure(text="Задача: Файлы загружены. Готов к кластеризации.")
        self.rebuild_dataset()
        self.set_status_text("Файлы загружены и дедуплицированы.")

    def remove_selected_files(self):
        selected = self.file_tree.selection()
        if not selected:
            self.set_status_text("Файлы не выделены.")
            return
        for item in selected:
            vals = self.file_tree.item(item, "values")
            if vals and len(vals) >= 5:
                path = vals[4]
                self.files_data.pop(path, None)
                self.files_tables.pop(path, None)
                self.files_meta.pop(path, None)
            self.file_tree.delete(item)
        self.rebuild_dataset()
        self.set_status_text("Выделенные файлы удалены.")

    def clear_all_files(self):
        self.files_data.clear()
        self.files_tables.clear()
        self.files_meta.clear()
        for item in self.file_tree.get_children():
            self.file_tree.delete(item)
        self.rebuild_dataset()
        self.set_status_text("Список файлов полностью очищен.")

    def _on_dataset_option_changed(self):
        """Галочка дубликатов / порог просмотров изменились — пересобрать набор данных.
        Без этого настройка применялась только к файлам, загруженным ПОСЛЕ неё."""
        if not getattr(self, "files_data", None):
            return
        # <FocusOut> срабатывает при каждом уходе фокуса, даже если в поле ничего
        # не меняли, а пересборка — это полный concat + groupby по всем файлам
        # (на сотнях тысяч строк — секунды заморозки и лишняя строка в журнале).
        try:
            state = (str(self.entry_min_views.get()).strip(), bool(self.cb_keep_dupes.get()))
        except Exception:
            state = None
        if state is not None and state == getattr(self, "_dataset_opts_applied", None):
            return
        try:
            self.rebuild_dataset()
            self._dataset_opts_applied = state
        except Exception:
            pass

    def rebuild_dataset(self):
        if not self.files_data:
            self.df_in = None
            self.lbl_dataset_info.configure(text="Файлы не выбраны. Добавьте файлы для кластеризации.")
            self.btn_run.configure(state="disabled", text="▶  Кластеризовать")
            return

        total_raw = sum(len(q) for q in self.files_data.values())
        unique_queries = list(dict.fromkeys(q for qs in self.files_data.values() for q in qs))
        n_unique = len(unique_queries)
        duplicates = total_raw - n_unique
        keep_dupes = bool(self.cb_keep_dupes.get())

        # list(...) обязателен: словарь наполняет фоновый поток чтения файлов, и
        # изменение настроек во время загрузки папки роняло перебор с
        # RuntimeError: OrderedDict mutated during iteration
        tables = [t for pth, t in list(getattr(self, "files_tables", {}).items())
                  if pth in self.files_data]
        if tables and any(len(t.columns) > 1 for t in tables):
            df_all = pd.concat(tables, ignore_index=True, sort=False)
            if not keep_dupes:
                # ВАЖНО: раньше здесь стоял drop_duplicates("query", keep="first"),
                # который выбрасывал строки вместе с их цифрами. При загрузке файла
                # за май и файла за июль просмотры июля просто пропадали, а если
                # колонки назывались по-разному — второй период становился NaN.
                # Теперь дубликаты СУММИРУЮТСЯ (как и обещает подсказка у галочки).
                df_all = self._aggregate_duplicates(df_all)
            # фильтр по минимальным просмотрам (если есть числовая колонка «итого»)
            metric = next((c for c in df_all.columns
                           if c != "query" and pd.api.types.is_numeric_dtype(df_all[c])
                           and any(k in str(c).lower() for k in ("total", "итог", "всего"))), None)
            try:
                min_v = int(self.entry_min_views.get().strip() or 0)
            except Exception:
                min_v = 0
            if min_v > 0:
                if metric:
                    before = len(df_all)
                    df_all = df_all[df_all[metric].fillna(0) >= min_v]
                    self.log_message(f"Фильтр «{metric} >= {min_v}»: осталось {len(df_all):,} из {before:,}".replace(",", " "))
                else:
                    # раньше порог молча игнорировался, если подходящей колонки нет
                    self.log_message(f"Фильтр «мин. просмотры = {min_v}» не применён: "
                                     f"в файлах нет числовой колонки «итого/total/всего».")
            self.df_in = df_all.reset_index(drop=True)
            n_rows = len(self.df_in)
            if not keep_dupes:
                n_unique = n_rows
        else:
            self.df_in = pd.DataFrame({"query": unique_queries})
            n_rows = len(self.df_in)
        n_files = len(self.files_data)

        if keep_dupes:
            info_text = (
                f"📁 Файлов: {n_files}   |   "
                f"Строк для кластеризации: {n_rows:,}   |   "
                f"Уникальных запросов: {n_unique:,}  (дубликаты сохранены)"
            ).replace(",", " ")
        else:
            info_text = (
                f"📁 Файлов: {n_files}   |   "
                f"Всего строк: {total_raw:,}   |   "
                f"Уникальных запросов: {n_unique:,}  (объединено дубликатов: {duplicates:,})"
            ).replace(",", " ")

        self.lbl_dataset_info.configure(text=info_text)
        self.btn_run.configure(
            state="normal" if n_rows > 0 else "disabled",
            text=f"▶  Кластеризовать ({n_rows:,} запросов)".replace(",", " ")
        )

    @staticmethod
    def _aggregate_duplicates(df):
        """Схлопывает повторяющиеся тексты запроса: числовые колонки суммируются,
        текстовые берутся первые. Та же логика, что и в group_queries.cluster_queries,
        просто выполненная раньше — чтобы фильтр по просмотрам и счётчики в интерфейсе
        видели уже сложенные цифры."""
        if "query" not in df.columns or not len(df):
            return df
        others = [c for c in df.columns if c != "query"]
        if not others:
            return df.drop_duplicates("query", keep="first")
        num_cols = [c for c in others if pd.api.types.is_numeric_dtype(df[c])]
        txt_cols = [c for c in others if c not in num_cols]
        agg = {c: "sum" for c in num_cols}
        agg.update({c: "first" for c in txt_cols})
        try:
            return df.groupby("query", as_index=False, sort=False).agg(agg)
        except Exception:
            # на всякий случай не оставляем пользователя без результата
            return df.drop_duplicates("query", keep="first")

    # =================================================================
    #  ВКЛАДКА 2: Настройки
    # =================================================================
    def setup_settings_tab(self):
        scroll = ctk.CTkScrollableFrame(self.tab_settings, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        # 0. Тип данных (профиль правил)
        box_prof = ctk.CTkFrame(scroll)
        box_prof.pack(fill="x", padx=10, pady=(10, 5))
        ctk.CTkLabel(box_prof, text="0. Тип данных (какие правила применять)",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=12, pady=(10, 5))
        self.combo_profile = ctk.CTkOptionMenu(
            box_prof, width=330,
            values=["Поисковые запросы", "Названия видео (заголовки)", "English queries / titles (EN)"])
        self.combo_profile.set("Поисковые запросы")
        self.combo_profile.pack(anchor="w", padx=12, pady=(0, 6))
        CTkToolTip(self.combo_profile,
                   "«Поисковые запросы» — базовый набор правил.\n"
                   "«Названия видео» — добавляет рубрики под контент: таро и гороскопы, "
                   "обзоры, уроки по классам, аудиокниги, рыбалка, стримы, мемы, выпуски.\n"
                   "«English queries / titles (EN)» — профиль правил для англоязычных запросов и заголовков.")
        row_mv = ctk.CTkFrame(box_prof, fg_color="transparent")
        row_mv.pack(fill="x", padx=12, pady=(0, 4))
        ctk.CTkLabel(row_mv, text="Брать только строки с просмотрами ≥").pack(side="left")
        self.entry_min_views = ctk.CTkEntry(row_mv, width=90)
        self.entry_min_views.insert(0, "0")
        self.entry_min_views.pack(side="left", padx=8)
        # Раньше порог применялся только в момент загрузки файлов: изменили его
        # ПОСЛЕ загрузки — и он молча не срабатывал
        self.entry_min_views.bind("<FocusOut>", lambda e: self._on_dataset_option_changed())
        self.entry_min_views.bind("<Return>", lambda e: self._on_dataset_option_changed())
        ctk.CTkLabel(row_mv, text="(0 — без фильтра; работает, если в файле есть колонка «итого»)",
                     text_color="#8a8a8a", font=ctk.CTkFont(size=11)).pack(side="left")

        self.cb_keep_dupes = ctk.CTkCheckBox(
            box_prof, text="Оставлять дубликаты (строка на каждый URL)",
            command=self._on_dataset_option_changed)
        self.cb_keep_dupes.pack(anchor="w", padx=12, pady=(2, 10))
        CTkToolTip(self.cb_keep_dupes,
                   "ВЫКЛ: одинаковые названия схлопываются в одну строку, просмотры "
                   "суммируются — удобно, когда нужен список тем.\n\n"
                   "ВКЛ: в выгрузке остаётся каждая исходная строка со своим URL и своими "
                   "просмотрами, даже если название совпадает. Нужно, когда отчитываются "
                   "по URL: разные видео могут называться одинаково, и ресурсы тратились "
                   "на каждое.\n\nНа скорость почти не влияет: кластеризация всё равно "
                   "считается по уникальным текстам, а потом разворачивается на все строки.")

        # 1. Смысловые эмбеддинги
        box_emb = ctk.CTkFrame(scroll)
        box_emb.pack(fill="x", padx=10, pady=(10, 5))

        lbl_emb_title = ctk.CTkLabel(
            box_emb,
            text="1. Смысловая кластеризация (model2vec, без torch)",
            font=ctk.CTkFont(size=15, weight="bold")
        )
        lbl_emb_title.pack(anchor="w", padx=12, pady=(10, 5))

        self.cb_embed = ctk.CTkCheckBox(
            box_emb,
            text="Группировать остаток по смыслу (если модель доступна)",
            font=ctk.CTkFont(size=13)
        )
        self.cb_embed.select() if G.USE_EMBEDDINGS else self.cb_embed.deselect()
        self.cb_embed.pack(anchor="w", padx=12, pady=5)
        CTkToolTip(self.cb_embed, "Включает векторные эмбеддинги для объединения синонимов и перефразировок в диффузных группах.")

        dir_row = ctk.CTkFrame(box_emb, fg_color="transparent")
        dir_row.pack(fill="x", padx=12, pady=5)

        ctk.CTkLabel(dir_row, text="Папка с локальной моделью (офлайн):", font=ctk.CTkFont(weight="bold")).pack(side="left")
        self.entry_embed_dir = ctk.CTkEntry(dir_row, width=220)
        self.entry_embed_dir.insert(0, G.EMBED_MODEL_DIR)
        self.entry_embed_dir.pack(side="left", padx=10)

        lbl_emb_desc = ctk.CTkLabel(
            box_emb,
            text="Если папка есть — модель работает 100% офлайн. Без модели движок использует классический TF-IDF.",
            text_color="#888888", font=ctk.CTkFont(size=12), justify="left"
        )
        lbl_emb_desc.pack(anchor="w", padx=12, pady=(0, 10))

        # 2. Степень дробления подрубрик
        box_split = ctk.CTkFrame(scroll)
        box_split.pack(fill="x", padx=10, pady=5)

        lbl_split_title = ctk.CTkLabel(
            box_split,
            text="2. Степень дробления подрубрик",
            font=ctk.CTkFont(size=15, weight="bold")
        )
        lbl_split_title.pack(anchor="w", padx=12, pady=(10, 5))

        row1 = ctk.CTkFrame(box_split, fg_color="transparent")
        row1.pack(fill="x", padx=12, pady=5)
        ctk.CTkLabel(row1, text="Целевой размер подрубрики (запросов):", font=ctk.CTkFont(weight="bold")).pack(side="left")
        self.lbl_target_val = ctk.CTkLabel(row1, text=str(G.SUB_TARGET), font=ctk.CTkFont(size=13, weight="bold"), text_color="#17a2b8")
        self.lbl_target_val.pack(side="left", padx=10)
        self.slider_target = ctk.CTkSlider(
            row1, from_=100, to=3000, number_of_steps=58,
            command=lambda v: self.lbl_target_val.configure(text=str(int(v)))
        )
        self.slider_target.set(G.SUB_TARGET)
        self.slider_target.pack(side="left", fill="x", expand=True, padx=15)
        CTkToolTip(self.slider_target, "Желаемый объем группы запросов. Меньше значение → больше мелких подрубрик.")

        row2 = ctk.CTkFrame(box_split, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(5, 10))
        ctk.CTkLabel(row2, text="Потолок числа подрубрик в рубрике:", font=ctk.CTkFont(weight="bold")).pack(side="left")
        self.lbl_max_val = ctk.CTkLabel(row2, text=str(G.SUB_MAX), font=ctk.CTkFont(size=13, weight="bold"), text_color="#17a2b8")
        self.lbl_max_val.pack(side="left", padx=10)
        self.slider_max = ctk.CTkSlider(
            row2, from_=5, to=200, number_of_steps=39,
            command=lambda v: self.lbl_max_val.configure(text=str(int(v)))
        )
        self.slider_max.set(G.SUB_MAX)
        self.slider_max.pack(side="left", fill="x", expand=True, padx=15)
        CTkToolTip(self.slider_max, "Максимально допустимое число подрубрик в одной крупной рубрике.")

        # 3. Настройки ИИ-ассистента (OpenRouter / NVIDIA NIM)
        box_ai = ctk.CTkFrame(scroll)
        box_ai.pack(fill="x", padx=10, pady=5)

        lbl_ai_title = ctk.CTkLabel(
            box_ai,
            text="3. Настройки ИИ-ассистента (OpenRouter / NVIDIA NIM)",
            font=ctk.CTkFont(size=15, weight="bold")
        )
        lbl_ai_title.pack(anchor="w", padx=12, pady=(10, 5))

        # Провайдер
        row_prov = ctk.CTkFrame(box_ai, fg_color="transparent")
        row_prov.pack(fill="x", padx=12, pady=5)
        ctk.CTkLabel(row_prov, text="Провайдер ИИ:", font=ctk.CTkFont(weight="bold"), width=150, anchor="w").pack(side="left")

        self.combo_provider = ctk.CTkOptionMenu(
            row_prov,
            values=["OpenRouter (Бесплатные модели)", "NVIDIA NIM"],
            command=self.on_provider_changed,
            width=280
        )
        if self.ai_config.get("provider") == "nvidia_nim":
            self.combo_provider.set("NVIDIA NIM")
        else:
            self.combo_provider.set("OpenRouter (Бесплатные модели)")
        self.combo_provider.pack(side="left", padx=5)
        CTkToolTip(self.combo_provider, "Выберите провайдер: OpenRouter (множество бесплатных моделей) или NVIDIA NIM.")

        # API Ключ
        row_key = ctk.CTkFrame(box_ai, fg_color="transparent")
        row_key.pack(fill="x", padx=12, pady=5)
        ctk.CTkLabel(row_key, text="API-ключ:", font=ctk.CTkFont(weight="bold"), width=150, anchor="w").pack(side="left")

        self.entry_ai_key = ctk.CTkEntry(row_key, width=380, show="*")
        curr_key = self.ai_config.get("openrouter_api_key" if self.combo_provider.get().startswith("OpenRouter") else "nvidia_api_key", "")
        self.entry_ai_key.insert(0, curr_key)
        self.entry_ai_key.pack(side="left", padx=5)
        CTkToolTip(self.entry_ai_key, "Введите ваш API-ключ от выбранного сервиса.")

        self.btn_toggle_key = ctk.CTkButton(
            row_key, text="👁", width=36, height=28,
            fg_color="#444444", hover_color="#555555",
            command=self.toggle_key_visibility
        )
        self.btn_toggle_key.pack(side="left", padx=5)
        CTkToolTip(self.btn_toggle_key, "Показать/скрыть символы API-ключа.")

        # Выбор модели
        row_model = ctk.CTkFrame(box_ai, fg_color="transparent")
        row_model.pack(fill="x", padx=12, pady=5)
        ctk.CTkLabel(row_model, text="Модель нейросети:", font=ctk.CTkFont(weight="bold"), width=150, anchor="w").pack(side="left")

        self.combo_model = ctk.CTkOptionMenu(row_model, values=["Загрузка моделей..."], width=380)
        self.combo_model.pack(side="left", padx=5)
        CTkToolTip(self.combo_model, "Выберите активную модель для обработки запросов.")

        self.btn_refresh_models = ctk.CTkButton(
            row_model, text="🔄 Обновить список",
            fg_color="#17a2b8", hover_color="#138496",
            command=self.refresh_ai_models, height=28
        )
        self.btn_refresh_models.pack(side="left", padx=5)
        CTkToolTip(self.btn_refresh_models, "Запросить свежий список актуальных бесплатных моделей с OpenRouter.")

        # Потоки и проверка
        row_threads = ctk.CTkFrame(box_ai, fg_color="transparent")
        row_threads.pack(fill="x", padx=12, pady=5)
        ctk.CTkLabel(row_threads, text="Параллельные потоки:", font=ctk.CTkFont(weight="bold"), width=150, anchor="w").pack(side="left")

        self.lbl_threads_val = ctk.CTkLabel(row_threads, text=str(self.ai_config.get("num_threads", 2)), font=ctk.CTkFont(size=13, weight="bold"), text_color="#17a2b8")
        self.lbl_threads_val.pack(side="left", padx=5)
        self.slider_threads = ctk.CTkSlider(
            row_threads, from_=1, to=2, number_of_steps=1, width=120,
            command=lambda v: self.lbl_threads_val.configure(text=str(int(v)))
        )
        self.slider_threads.set(self.ai_config.get("num_threads", 2))
        self.slider_threads.pack(side="left", padx=10)
        CTkToolTip(self.slider_threads, "Количество одновременных потоков (1-2) для соблюдения лимитов бесплатных API.")

        self.btn_test_ai = ctk.CTkButton(
            row_threads, text="🔌 Проверить связь",
            fg_color="#1f538d", hover_color="#14375e",
            command=self.test_ai_connection, height=30
        )
        self.btn_test_ai.pack(side="left", padx=15)
        CTkToolTip(self.btn_test_ai, "Отправить тестовый запрос для проверки валидности API-ключа и доступности модели.")

        self.btn_save_ai = ctk.CTkButton(
            row_threads, text="💾 Сохранить настройки ИИ",
            fg_color="#28a745", hover_color="#218838",
            command=self.save_ai_settings, height=30
        )
        self.btn_save_ai.pack(side="left", padx=5)
        CTkToolTip(self.btn_save_ai, "Сохранить текущие параметры ИИ на диск.")

        self.lbl_ai_test_res = ctk.CTkLabel(box_ai, text="", font=ctk.CTkFont(size=12), text_color="gray")
        self.lbl_ai_test_res.pack(anchor="w", padx=12, pady=(0, 10))

        # Инициализируем список моделей БЕЗ сети: окно должно открыться сразу.
        # Настоящий список подтянется фоном сразу после появления окна.
        self.update_models_dropdown(allow_network=False)
        self.after(800, self._load_models_in_background)

        # ---------- Поисковые консоли ----------
        self.sc_config = SC.load_config()
        try:
            self.mau_coef = float(self.sc_config.get("mau_coef", G.MAU_COEF))
        except Exception:
            self.mau_coef = G.MAU_COEF
        box_sc = ctk.CTkFrame(scroll)
        box_sc.pack(fill="x", padx=10, pady=(10, 5))
        ctk.CTkLabel(box_sc, text="4. Отчётность: MAU и позиции из консолей",
                     font=ctk.CTkFont(size=15, weight="bold")).pack(anchor="w", padx=12, pady=(10, 2))

        row_mau = ctk.CTkFrame(box_sc, fg_color="transparent")
        row_mau.pack(fill="x", padx=12, pady=(2, 8))
        ctk.CTkLabel(row_mau, text="Коэффициент MAU:", font=ctk.CTkFont(weight="bold"),
                     width=190, anchor="w").pack(side="left")
        self.entry_mau_coef = ctk.CTkEntry(row_mau, width=90)
        self.entry_mau_coef.insert(0, str(self.sc_config.get("mau_coef", G.MAU_COEF)))
        self.entry_mau_coef.pack(side="left", padx=5)
        self.entry_mau_coef.bind("<FocusOut>", self._on_mau_coef_changed)
        self.entry_mau_coef.bind("<Return>", self._on_mau_coef_changed)
        ctk.CTkLabel(row_mau, text="(просмотры × коэффициент = оценка MAU; проверено на отчёте: 0,61)",
                     text_color="#8a8a8a", font=ctk.CTkFont(size=11)).pack(side="left", padx=6)
        ctk.CTkLabel(row_mau, text="Тем в ТОПе:", font=ctk.CTkFont(weight="bold")).pack(side="left", padx=(18, 4))
        self.entry_top_n = ctk.CTkEntry(row_mau, width=60)
        self.entry_top_n.insert(0, str(self.sc_config.get("top_n", 10)))
        self.entry_top_n.pack(side="left")
        ctk.CTkLabel(box_sc,
                     text="Официальные API вашего сайта: бесплатно, без парсинга выдачи. "
                          "Как получить доступы — в файле ПОИСКОВЫЕ_КОНСОЛИ.md рядом с программой.",
                     font=ctk.CTkFont(size=11), text_color="#8a8a8a",
                     wraplength=820, justify="left").pack(anchor="w", padx=12, pady=(0, 8))

        def _sc_row(parent, label, value, show=None, width=420):
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=3)
            ctk.CTkLabel(row, text=label, font=ctk.CTkFont(weight="bold"),
                         width=190, anchor="w").pack(side="left")
            e = ctk.CTkEntry(row, width=width, show=show)
            if value:
                e.insert(0, value)
            e.pack(side="left", padx=5)
            return row, e

        cfgsc = self.sc_config
        ctk.CTkLabel(box_sc, text="Яндекс.Вебмастер", font=ctk.CTkFont(size=13, weight="bold"),
                     text_color="#ffcc00").pack(anchor="w", padx=12, pady=(6, 2))
        row_ya, self.entry_ya_token = _sc_row(box_sc, "OAuth-токен:", cfgsc.get("yandex_token", ""), show="*")
        self.btn_ya_hosts = ctk.CTkButton(row_ya, text="Показать сайты", width=130, height=28,
                                          fg_color="#444444", hover_color="#555555",
                                          command=self.sc_show_hosts)
        self.btn_ya_hosts.pack(side="left", padx=5)
        CTkToolTip(self.btn_ya_hosts, "Проверить токен и показать host_id доступных сайтов.")
        _, self.entry_ya_host = _sc_row(box_sc, "host_id сайта:", cfgsc.get("yandex_host_id", ""))

        ctk.CTkLabel(box_sc, text="Google Search Console", font=ctk.CTkFont(size=13, weight="bold"),
                     text_color="#4285F4").pack(anchor="w", padx=12, pady=(10, 2))
        _, self.entry_g_id = _sc_row(box_sc, "client_id:", cfgsc.get("google_client_id", ""))
        _, self.entry_g_secret = _sc_row(box_sc, "client_secret:", cfgsc.get("google_client_secret", ""), show="*")
        _, self.entry_g_refresh = _sc_row(box_sc, "refresh_token:", cfgsc.get("google_refresh_token", ""), show="*")
        row_gs, self.entry_g_site = _sc_row(box_sc, "Адрес сайта:", cfgsc.get("google_site", ""), width=280)
        self.btn_g_sites = ctk.CTkButton(row_gs, text="Показать сайты", width=130, height=28,
                                         fg_color="#444444", hover_color="#555555",
                                         command=self.sc_show_google_sites)
        self.btn_g_sites.pack(side="left", padx=5)
        CTkToolTip(self.btn_g_sites, "Проверить доступ и показать сайты, доступные аккаунту.")

        row_days = ctk.CTkFrame(box_sc, fg_color="transparent")
        row_days.pack(fill="x", padx=12, pady=(8, 4))
        ctk.CTkLabel(row_days, text="Период, дней:", font=ctk.CTkFont(weight="bold"),
                     width=190, anchor="w").pack(side="left")
        self.entry_sc_days = ctk.CTkEntry(row_days, width=80)
        self.entry_sc_days.insert(0, str(cfgsc.get("days", 28)))
        self.entry_sc_days.pack(side="left", padx=5)
        ctk.CTkLabel(row_days, text="(консоли отдают последние сутки неполно, поэтому берём с отступом в 3 дня)",
                     text_color="#8a8a8a", font=ctk.CTkFont(size=11)).pack(side="left", padx=6)

        self.btn_save_sc = ctk.CTkButton(box_sc, text="💾 Сохранить доступы консолей",
                                         fg_color="#6f42c1", hover_color="#59339d",
                                         command=self.save_sc_settings)
        self.btn_save_sc.pack(anchor="w", padx=12, pady=(6, 12))

    def toggle_key_visibility(self):
        if self.entry_ai_key.cget("show") == "*":
            self.entry_ai_key.configure(show="")
            self.btn_toggle_key.configure(text="🔒")
        else:
            self.entry_ai_key.configure(show="*")
            self.btn_toggle_key.configure(text="👁")

    def on_provider_changed(self, choice):
        is_openrouter = choice.startswith("OpenRouter")
        self.entry_ai_key.delete(0, "end")
        saved_key = self.ai_config.get("openrouter_api_key" if is_openrouter else "nvidia_api_key", "")
        self.entry_ai_key.insert(0, saved_key)
        self.update_models_dropdown()
        self.set_status_text(f"Выбран провайдер: {choice}")

    def get_selected_model_id(self):
        choice = self.combo_model.get().strip()
        return self.model_display_to_id.get(choice, choice)

    def update_models_dropdown(self, force_refresh=False, allow_network=True):
        """allow_network=False — только кэш и запасной список, без похода в сеть.
        Используется при построении окна, чтобы старт не ждал ответа OpenRouter."""
        prov = "openrouter" if self.combo_provider.get().startswith("OpenRouter") else "nvidia_nim"
        self.model_display_to_id = {}
        self.model_id_to_display = {}

        if prov == "nvidia_nim":
            for m_id, m_label in AI.NVIDIA_NIM_MODELS:
                self.model_display_to_id[m_label] = m_id
                self.model_id_to_display[m_id] = m_label

            labels = list(self.model_display_to_id.keys())
            self.combo_model.configure(values=labels)
            saved_id = self.ai_config.get("nvidia_model", AI.NVIDIA_NIM_MODELS[0][0])
            display = self.model_id_to_display.get(saved_id, labels[0])
            self.combo_model.set(display)
            self.btn_refresh_models.configure(state="disabled")
        else:
            self.btn_refresh_models.configure(state="normal")
            free_models = (AI.fetch_openrouter_free_models(force_refresh=force_refresh)
                           if allow_network else AI.cached_openrouter_models())
            if free_models:
                for m in free_models:
                    self.model_display_to_id[m["name"]] = m["id"]
                    self.model_id_to_display[m["id"]] = m["name"]

                labels = list(self.model_display_to_id.keys())
                self.combo_model.configure(values=labels)
                saved_id = self.ai_config.get("openrouter_model", free_models[0]["id"])
                display = self.model_id_to_display.get(saved_id, labels[0])
                self.combo_model.set(display)
            else:
                fallback = [
                    ("deepseek/deepseek-chat:free", "🇷🇺 [RU: Отлично] DeepSeek Chat (free)"),
                    ("google/gemini-2.0-flash-lite-preview:free", "🇷🇺 [RU: Отлично] Gemini 2.0 Flash Lite (free)"),
                    ("meta-llama/llama-3.3-70b-instruct:free", "🇷🇺 [RU: Хорошо] Llama 3.3 70B (free)")
                ]
                for m_id, m_label in fallback:
                    self.model_display_to_id[m_label] = m_id
                    self.model_id_to_display[m_id] = m_label

                labels = list(self.model_display_to_id.keys())
                self.combo_model.configure(values=labels)
                self.combo_model.set(labels[0])

    def _load_models_in_background(self):
        """Догрузка списка моделей после открытия окна — молча, без диалогов."""
        if not self.combo_provider.get().startswith("OpenRouter"):
            return
        if AI.cached_openrouter_models():
            return

        def worker():
            try:
                free_m = AI.fetch_openrouter_free_models()
            except Exception:
                free_m = None

            def update_ui():
                if not free_m:
                    return
                try:
                    # Если пользователь за это время уже выбрал модель руками,
                    # не затираем его выбор списком из сети
                    picked = self.combo_model.get()
                    self.update_models_dropdown()
                    if picked in self.model_display_to_id:
                        self.combo_model.set(picked)
                except Exception:
                    pass
            self.after(0, update_ui)

        threading.Thread(target=worker, daemon=True).start()

    def refresh_ai_models(self):
        self.set_status_text("Обновление списка бесплатных моделей с OpenRouter (фильтр RU)...")
        self.btn_refresh_models.configure(state="disabled", text="⏳ Загрузка...")
        self.update_idletasks()   # update() крутит весь цикл событий внутри колбэка

        def worker():
            free_m = AI.fetch_openrouter_free_models(force_refresh=True)
            def update_ui():
                self.btn_refresh_models.configure(state="normal", text="🔄 Обновить список")
                if free_m:
                    self.update_models_dropdown()
                    self.set_status_text(f"Найдено {len(free_m)} русскоязычных бесплатных моделей OpenRouter!")
                    messagebox.showinfo(
                        "Модели OpenRouter",
                        f"Успешно обновлено!\nНайдено {len(free_m)} качественных бесплатных моделей для русского языка."
                    )
                else:
                    self.set_status_text("Не удалось связаться с OpenRouter.")
                    messagebox.showwarning("Внимание", "Не удалось загрузить список. Проверьте подключение к сети.")
            self.after(0, update_ui)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _modal_after(top, fn):
        """Отложенный вызов в модальном окне с проверкой, что окно ещё живо.

        Раньше колбэк прогресса звал top.after() на уже закрытом окне: летел
        TclError прямо в рабочий поток ИИ, поток умирал, результат терялся,
        и пользователь не видел ни результата, ни ошибки.

        Проверка «окно живо» делается ВНУТРИ колбэка, то есть в главном
        потоке. Раньше winfo_exists() вызывался прямо здесь, из рабочего
        потока, и это давало две беды сразу: лишний обмен с Tcl из чужого
        потока (в отличие от after(), которому ответ не нужен) и гонку —
        между «окно ещё живо» и моментом, когда колбэк реально выполнится,
        пользователь успевает нажать «Закрыть», а Tk не отменяет уже
        поставленные в очередь after-колбэки. На многочасовой разметке
        интентов таких тиков тысячи."""
        def _guarded():
            try:
                if top.winfo_exists():
                    fn()
            except Exception:
                pass
        try:
            top.after(0, _guarded)
        except Exception:
            pass

    def _current_ai_settings(self):
        """Актуальные настройки ИИ: сначала то, что СЕЙЧАС в полях вкладки «Настройки»,
        и только потом сохранённый на диск конфиг.

        Раньше сценарии ИИ читали исключительно сохранённый конфиг, а «Проверить
        связь» — поля. Из-за этого пользователь вставлял ключ, получал «✅ Соединение
        установлено», шёл на вкладку 2 и видел «API-ключ не задан»."""
        cfg = dict(self.ai_config)
        try:
            if hasattr(self, "combo_provider"):
                cfg["provider"] = ("openrouter"
                                   if self.combo_provider.get().startswith("OpenRouter")
                                   else "nvidia_nim")
            prov = cfg.get("provider", "openrouter")
            key_field = "openrouter_api_key" if prov == "openrouter" else "nvidia_api_key"
            model_field = "openrouter_model" if prov == "openrouter" else "nvidia_model"
            if hasattr(self, "entry_ai_key"):
                k = self.entry_ai_key.get().strip()
                if k:
                    cfg[key_field] = k
            if hasattr(self, "combo_model"):
                m = self.get_selected_model_id()
                if m:
                    cfg[model_field] = m
            if hasattr(self, "slider_threads"):
                cfg["num_threads"] = int(self.slider_threads.get())
        except Exception:
            pass
        return cfg

    def _ai_params(self):
        """(cfg, provider, key, model, threads, batch_size) для запуска сценариев ИИ."""
        cfg = self._current_ai_settings()
        prov = cfg.get("provider", "openrouter")
        key = cfg.get("openrouter_api_key" if prov == "openrouter" else "nvidia_api_key", "")
        model = cfg.get("openrouter_model" if prov == "openrouter" else "nvidia_model", "")
        threads = max(1, min(int(cfg.get("num_threads", 2) or 1), 2))
        # batch_size лежал в ai_config.json, но никуда не передавался — работали
        # зашитые в ai_engine значения, и уменьшить пакет из интерфейса было нельзя
        try:
            batch = int(cfg.get("batch_size", 0) or 0)
        except Exception:
            batch = 0
        batch = batch if 5 <= batch <= 200 else 0
        return cfg, prov, key, model, threads, batch

    # =================================================================
    #  ПОИСКОВЫЕ КОНСОЛИ: Яндекс.Вебмастер + Google Search Console
    # =================================================================
    def _read_report_settings(self):
        """Коэффициент MAU и размер ТОПа из полей настроек, с проверкой значений.

        Мусор в поле не должен ронять отчёт и не должен молча обнулять MAU:
        при недопустимом значении возвращаем значения по умолчанию."""
        coef = G.MAU_COEF
        try:
            v = float(str(self.entry_mau_coef.get()).strip().replace(",", "."))
            if 0 < v <= 100:
                coef = v
        except Exception:
            pass
        top_n = 10
        try:
            n = int(str(self.entry_top_n.get()).strip())
            if 1 <= n <= 100:
                top_n = n
        except Exception:
            pass
        # Держим self.mau_coef в согласии с полем. Раньше он обновлялся ТОЛЬКО в
        # save_sc_settings: изменил коэффициент, не нажал «Сохранить доступы
        # консолей» — и на экране MAU считался по старому значению, а в XLSX
        # (там читается это же поле напрямую) по новому.
        self.mau_coef = coef
        return coef, top_n

    def save_sc_settings(self):
        cfg = dict(getattr(self, "sc_config", {}) or SC.load_config())
        coef, top_n = self._read_report_settings()
        cfg["mau_coef"] = coef
        cfg["top_n"] = top_n
        self.mau_coef = coef
        cfg["yandex_token"] = self.entry_ya_token.get().strip()
        cfg["yandex_host_id"] = self.entry_ya_host.get().strip()
        cfg["google_client_id"] = self.entry_g_id.get().strip()
        cfg["google_client_secret"] = self.entry_g_secret.get().strip()
        cfg["google_refresh_token"] = self.entry_g_refresh.get().strip()
        cfg["google_site"] = self.entry_g_site.get().strip()
        try:
            cfg["days"] = max(1, min(int(self.entry_sc_days.get().strip() or 28), 480))
        except Exception:
            cfg["days"] = 28
        self.sc_config = cfg
        if SC.save_config(cfg):
            self.set_status_text("Настройки поисковых консолей сохранены.")
            messagebox.showinfo("Успех", "Настройки сохранены.")
        else:
            messagebox.showerror("Ошибка", "Не удалось записать файл настроек.")

    def sc_show_hosts(self):
        """Показывает сайты, доступные токену Яндекса — чтобы взять оттуда host_id."""
        token = self.entry_ya_token.get().strip()
        if not token:
            messagebox.showwarning("Внимание", "Сначала укажите OAuth-токен Яндекса.")
            return
        self.btn_ya_hosts.configure(state="disabled", text="⏳")

        def worker():
            try:
                hosts = SC.yandex_hosts(token)
                msg = ("\n".join(f"{h['url']}\n   host_id: {h['host_id']}" for h in hosts)
                       or "Токену не доступен ни один сайт.")
                err = None
            except Exception as e:
                msg, err = None, str(e)

            def done():
                self.btn_ya_hosts.configure(state="normal", text="Показать сайты")
                if err:
                    messagebox.showerror("Яндекс.Вебмастер", err[:800])
                else:
                    messagebox.showinfo("Доступные сайты", msg[:1500])
            self.after(0, done)

        threading.Thread(target=worker, daemon=True).start()

    def sc_show_google_sites(self):
        """Показывает сайты, доступные в Search Console — заодно проверяет ключи."""
        cid = self.entry_g_id.get().strip()
        csec = self.entry_g_secret.get().strip()
        ref = self.entry_g_refresh.get().strip()
        if not (cid and csec and ref):
            messagebox.showwarning("Внимание", "Заполните client_id, client_secret и refresh_token.")
            return
        self.btn_g_sites.configure(state="disabled", text="⏳")

        def worker():
            try:
                tok = SC.google_access_token(cid, csec, ref)
                sites = SC.google_sites(tok)
                msg, err = ("\n".join(sites) or "Аккаунту не доступен ни один сайт."), None
            except Exception as e:
                msg, err = None, str(e)

            def done():
                self.btn_g_sites.configure(state="normal", text="Показать сайты")
                if err:
                    messagebox.showerror("Google Search Console", err[:800])
                else:
                    messagebox.showinfo("Доступные сайты", msg[:1500])
            self.after(0, done)

        threading.Thread(target=worker, daemon=True).start()

    def fetch_search_console(self):
        """Тянет позиции/показы/клики из консолей и приклеивает к результату."""
        if not self.struct or getattr(self, "source_out", None) is None:
            messagebox.showwarning("Внимание", "Сначала выполните кластеризацию.")
            return
        cfg = getattr(self, "sc_config", None) or SC.load_config()
        has_ya = bool(cfg.get("yandex_token") and cfg.get("yandex_host_id"))
        has_g = bool(cfg.get("google_client_id") and cfg.get("google_client_secret")
                     and cfg.get("google_refresh_token") and cfg.get("google_site"))
        if not (has_ya or has_g):
            messagebox.showwarning(
                "Не заданы доступы",
                "Во вкладке «3. Настройки» заполните доступы хотя бы к одной консоли:\n\n"
                "• Яндекс.Вебмастер: OAuth-токен и host_id\n"
                "• Google Search Console: client_id, client_secret, refresh_token и адрес сайта\n\n"
                "Как их получить — в файле ПОИСКОВЫЕ_КОНСОЛИ.md рядом с программой.")
            return
        if getattr(self, "is_fetching_sc", False):
            messagebox.showinfo("Загрузка", "Данные уже загружаются, подождите.")
            return
        if self.is_exporting or self.is_session_io:
            # По готовности эта операция подменяет self.source_out, а воркер
            # выгрузки читает его же: книга получилась бы наполовину из данных
            # без консолей, наполовину с ними
            messagebox.showinfo("Позиции",
                                "Дождитесь окончания выгрузки — позиции подтянутся после неё.")
            return

        self.is_fetching_sc = True
        self.btn_sc_fetch.configure(state="disabled", text="⏳ Загрузка...")
        days = int(cfg.get("days", 28) or 28)
        cache_h = int(cfg.get("cache_hours", 24) or 0)
        date_to = datetime.date.today() - datetime.timedelta(days=3)   # свежие сутки консоли отдают неполно
        date_from = date_to - datetime.timedelta(days=days)
        d_from, d_to = date_from.isoformat(), date_to.isoformat()

        def worker():
            frames, errors = {}, []

            def prog(cur, tot, msg):
                self.msg_queue.put(("status_text", msg))

            if has_ya:
                try:
                    key = f"ya_{cfg['yandex_host_id']}_{d_from}_{d_to}"
                    df_ya = SC.cache_get(key, cache_h)
                    if df_ya is None:
                        df_ya = SC.yandex_fetch_queries(cfg["yandex_token"], cfg["yandex_host_id"],
                                                        d_from, d_to, progress=prog)
                        SC.cache_put(key, df_ya)
                    else:
                        self.msg_queue.put(("status_text", "Яндекс.Вебмастер: взято из кэша."))
                    frames["Яндекс"] = df_ya
                except Exception as e:
                    errors.append(f"Яндекс.Вебмастер: {e}")
            if has_g:
                try:
                    key = f"g_{cfg['google_site']}_{d_from}_{d_to}"
                    df_g = SC.cache_get(key, cache_h)
                    if df_g is None:
                        tok = SC.google_access_token(cfg["google_client_id"],
                                                     cfg["google_client_secret"],
                                                     cfg["google_refresh_token"])
                        df_g = SC.google_fetch_queries(tok, cfg["google_site"],
                                                       d_from, d_to, progress=prog)
                        SC.cache_put(key, df_g)
                    else:
                        self.msg_queue.put(("status_text", "Search Console: взято из кэша."))
                    frames["Google"] = df_g
                except Exception as e:
                    errors.append(f"Google Search Console: {e}")

            # Стыковка идёт ЗДЕСЬ, в фоновом потоке. Раньше SC.attach вызывался
            # в done(), то есть в главном потоке: на 300-500 тыс. строк это
            # заметная пауза в интерфейсе, а любое исключение улетало трейсбеком
            # в колбэк Tk — пользователь не видел ни ошибки, ни результата, и
            # уже скачанные данные консолей терялись.
            live = {k: v for k, v in frames.items() if v is not None and len(v)}
            merged, stats = None, {}
            if live:
                try:
                    merged, stats = SC.attach(self.source_out, live)
                except Exception as e:
                    errors.append(f"Не удалось приклеить данные к результату: {e}")
                    live = {}

            def done():
                try:
                    self.is_fetching_sc = False
                    self.btn_sc_fetch.configure(state="normal", text="📈 Позиции")
                    if not live:
                        messagebox.showerror("Данные не получены",
                                             "\n\n".join(errors) or "Консоли не вернули ни одной строки.")
                        return
                    self.sc_frames = live
                    if merged is not None:
                        self.source_out = merged
                    lines = [f"Период: {d_from} — {d_to}", ""]
                    for name, st in stats.items():
                        lines.append(f"{name}: получено {st['строк_в_консоли']:,} запросов, "
                                     f"совпало с вашими — {st['совпало_с_вашими']:,} "
                                     f"({st['процент']}%)".replace(",", " "))
                    if errors:
                        lines += ["", "Не удалось:"] + errors
                    lines += ["", "Колонки добавлены в выгрузку. В XLSX появится лист "
                                  "«Видимость по рубрикам»."]
                    self.set_status_text("Данные консолей загружены и приклеены к результату.")
                    messagebox.showinfo("Готово", "\n".join(lines)[:1500])
                except Exception as e:
                    # Голый колбэк Tk: без этого пользователь не увидел бы вообще ничего
                    self.set_status_text(f"Позиции: ошибка при показе результата — {e}")
                    messagebox.showerror("Ошибка", f"Данные получены, но показать их не удалось:\n{e}")
            self.after(0, done)

        threading.Thread(target=worker, daemon=True).start()

    def save_ai_settings(self):
        prov = "openrouter" if self.combo_provider.get().startswith("OpenRouter") else "nvidia_nim"
        key = self.entry_ai_key.get().strip()
        model_id = self.get_selected_model_id()
        threads = int(self.slider_threads.get())

        self.ai_config["provider"] = prov
        if prov == "openrouter":
            self.ai_config["openrouter_api_key"] = key
            self.ai_config["openrouter_model"] = model_id
        else:
            self.ai_config["nvidia_api_key"] = key
            self.ai_config["nvidia_model"] = model_id
        self.ai_config["num_threads"] = threads

        if AI.save_ai_config(self.ai_config):
            self.set_status_text("Настройки ИИ успешно сохранены на диск.")
            messagebox.showinfo("Успех", f"Настройки ИИ сохранены!\nВыбрана модель: {model_id}")
        else:
            messagebox.showerror("Ошибка", "Не удалось записать файл настроек.")

    def test_ai_connection(self):
        prov = "openrouter" if self.combo_provider.get().startswith("OpenRouter") else "nvidia_nim"
        key = self.entry_ai_key.get().strip()
        model_id = self.get_selected_model_id()

        self.btn_test_ai.configure(state="disabled", text="⏳ Проверка...")
        self.lbl_ai_test_res.configure(text=f"Проверка модели ({model_id})...", text_color="#17a2b8")
        self.set_status_text("Проверка связи с ИИ...")

        def worker():
            ok, msg = AI.test_ai_connection(prov, key, model_id)
            def update_ui():
                self.btn_test_ai.configure(state="normal", text="🔌 Проверить связь")
                if ok:
                    self.lbl_ai_test_res.configure(text=f"✅ {msg}", text_color="#28a745")
                    self.set_status_text("Проверка связи успешна!")
                    messagebox.showinfo("Тест ИИ", f"Соединение установлено!\nМодель: {model_id}\n{msg}")
                else:
                    self.lbl_ai_test_res.configure(text=f"❌ Ошибка: {msg[:100]}", text_color="#dc3545")
                    self.set_status_text("Ошибка при проверке связи с ИИ.")
                    messagebox.showerror("Ошибка теста ИИ", msg)
            self.after(0, update_ui)

        threading.Thread(target=worker, daemon=True).start()


    # =================================================================
    #  ВКЛАДКА 3: Результаты и ручная правка
    # =================================================================
    def setup_results_tab(self):
        # Верхняя панель действий
        self.frame_actions = ctk.CTkFrame(self.tab_results)
        self.frame_actions.pack(fill="x", padx=10, pady=(10, 5))

        # Панель в ДВА ряда: иначе при ширине окна ~1100 px правые кнопки
        # (в т.ч. «Экспорт») выдавливались за край и были не видны.
        act_row = ctk.CTkFrame(self.frame_actions, fg_color="transparent")
        act_row.pack(fill="x", padx=10, pady=(8, 2))
        act_row2 = ctk.CTkFrame(self.frame_actions, fg_color="transparent")
        act_row2.pack(fill="x", padx=10, pady=2)
        # Третий и четвёртый ряды — отдельно, чтобы не переполнять уже
        # подогнанный по ширине act_row2 (там уже фиксили выдавливание кнопок
        # за край окна)
        act_row3 = ctk.CTkFrame(self.frame_actions, fg_color="transparent")
        act_row3.pack(fill="x", padx=10, pady=2)
        act_row4 = ctk.CTkFrame(self.frame_actions, fg_color="transparent")
        act_row4.pack(fill="x", padx=10, pady=(2, 8))

        # Базовые действия
        self.btn_rename = ctk.CTkButton(
            act_row, text="✏️ Переименовать",
            fg_color="#1f538d", hover_color="#14375e",
            command=self.rename_sub_dialog, height=32, width=120
        )
        self.btn_rename.pack(side="left", padx=(0, 4))
        CTkToolTip(self.btn_rename, "Переименовать выбранную в дереве подрубрику.")

        self.btn_new_rub = ctk.CTkButton(
            act_row, text="➕ Новая рубрика",
            fg_color="#17a2b8", hover_color="#138496",
            command=self.new_rubric_dialog, height=32, width=120
        )
        self.btn_new_rub.pack(side="left", padx=4)
        CTkToolTip(self.btn_new_rub, "Создать новую пользовательскую рубрику в дереве.")

        self.btn_move_sub = ctk.CTkButton(
            act_row, text="📂 Перенести группу",
            fg_color="#444444", hover_color="#555555",
            command=self.move_sub_dialog, height=32, width=130
        )
        self.btn_move_sub.pack(side="left", padx=4)
        CTkToolTip(self.btn_move_sub, "Переместить выбранную подрубрику в другую основную рубрику.")

        self.btn_move_queries = ctk.CTkButton(
            act_row, text="➡️ Перенести запросы",
            fg_color="#444444", hover_color="#555555",
            command=self.move_queries_dialog, height=32, width=130
        )
        self.btn_move_queries.pack(side="left", padx=4)
        CTkToolTip(self.btn_move_queries, "Переместить выделенные в правом списке запросы в другую подрубрику.")

        self.btn_merge_sub = ctk.CTkButton(
            act_row, text="🔗 Объединить",
            fg_color="#444444", hover_color="#555555",
            command=self.merge_dialog, height=32, width=100
        )
        self.btn_merge_sub.pack(side="left", padx=4)
        CTkToolTip(self.btn_merge_sub, "Объединить текущую подрубрику с другой подрубрикой.")

        self.btn_undo = ctk.CTkButton(
            act_row, text="↶ Отменить",
            fg_color="#6c757d", hover_color="#5a6268",
            command=self.undo_last, height=32, width=100, state="disabled"
        )
        self.btn_undo.pack(side="left", padx=4)
        CTkToolTip(self.btn_undo, "Отменить последнее изменение структуры "
                                  "(перенос, объединение, переименование, ИИ-разбор).")

        # --- СЕССИЯ КЛАСТЕРИЗАЦИИ ---
        # Сохраняет/загружает всю структуру рубрик-подрубрик без повторной
        # кластеризации. Формат — тот же CSV, что и обычный экспорт (плюс
        # маленький JSON рядом с настройками), поэтому можно открыть и обычный
        # экспорт как сессию: если в нём есть колонки «Рубрика»/«Подрубрика» —
        # структура восстановится.
        self.btn_save_session = ctk.CTkButton(
            act_row3, text="💾 Сохранить сессию",
            fg_color="#495057", hover_color="#343a40",
            command=self.save_session, height=32, width=150
        )
        self.btn_save_session.pack(side="left", padx=(0, 4))
        CTkToolTip(self.btn_save_session,
                   "Сохранить текущую структуру рубрик/подрубрик и правки в файл, "
                   "чтобы не кластеризовать заново после обновления программы.\n\n"
                   "Файл кладётся туда, куда вы сами укажете (по умолчанию — рядом "
                   "с программой), никаких скрытых папок на диске.")

        self.btn_load_session = ctk.CTkButton(
            act_row3, text="📂 Загрузить сессию",
            fg_color="#495057", hover_color="#343a40",
            command=self.load_session, height=32, width=150
        )
        self.btn_load_session.pack(side="left", padx=4)
        CTkToolTip(self.btn_load_session,
                   "Загрузить ранее сохранённую сессию (или обычный CSV-экспорт) "
                   "вместо повторной кластеризации.")

        # --- ИНДЕКСАЦИЯ ПО БАЗЕ ВЕБМАСТЕРА ---
        # Сверяет URL из текущей выгрузки со СКАЧАННОЙ базой Вебмастера —
        # статус в поиске и дата последнего визита робота. Файл на десятки
        # ГБ программа читает сама, потоково (см. webmaster_index.py):
        # ничего собирать заранее не нужно, указывается скачанный файл как есть.
        self.btn_webmaster_index = ctk.CTkButton(
            act_row4, text="🌐 Индексация (Вебмастер)",
            fg_color="#495057", hover_color="#343a40",
            command=self.open_webmaster_index_modal, height=32, width=190
        )
        self.btn_webmaster_index.pack(side="left", padx=(0, 4))
        CTkToolTip(self.btn_webmaster_index,
                   "Сверить URL со скачанной базой Яндекс.Вебмастера «Все страницы "
                   "сайта, известные Вебмастеру»: статус в поиске и дата последнего "
                   "визита робота.\n\n"
                   "Указывается скачанный файл как есть — программа читает его сама. "
                   "Первый раз на файле в десятки ГБ это несколько минут (с прогрессом "
                   "и отменой), потом результат берётся из кэша за секунды.\n\n"
                   "После проверки данные сами добавятся в следующий экспорт "
                   "(XLSX/CSV) — отдельные колонки и два новых листа.")

        self.lbl_webmaster_status = ctk.CTkLabel(
            act_row4, text="База Вебмастера: не загружена", text_color="#888888",
            font=("Segoe UI", 11)
        )
        self.lbl_webmaster_status.pack(side="left", padx=(8, 0))

        # --- МАРКЕРЫ ТЕМАТИК ---
        self.btn_topic_markers = ctk.CTkButton(
            act_row4, text="🔤 Маркеры тематик",
            fg_color="#495057", hover_color="#343a40",
            command=self.open_topic_markers_window, height=32, width=160
        )
        self.btn_topic_markers.pack(side="left", padx=(16, 0))
        CTkToolTip(self.btn_topic_markers,
                   "Однословники по названиям видео, по которым тему можно найти в базе: "
                   "для каждой рубрики и подрубрики — самые характерные слова, сколько "
                   "видео их содержит, какая доля найденного по слову будет из этой темы "
                   "и сколько темы покрывают первые 5-10 слов вместе.\n\n"
                   "Слова, сидящие почти целиком в одной подтеме (как «роблокс» в "
                   "играх), показываются отдельным блоком и не вытесняют общие термины.\n\n"
                   "Словоформы приводятся к начальной форме через pymorphy3 (если установлен: "
                   "pip install pymorphy3 pymorphy3-dicts-ru), иначе склеиваются упрощённо.\n\n"
                   "Считается по всей базе (около минуты на 2 млн видео), результат "
                   "можно сохранить в XLSX.")

        # --- ИИ-КНОПКИ ---
        self.btn_ai_dissolve = ctk.CTkButton(
            act_row2, text="🤖 Разбор «Разного»",
            fg_color="#6f42c1", hover_color="#59339d",
            command=self.open_ai_dissolve_modal, height=32, width=140
        )
        self.btn_ai_dissolve.pack(side="left", padx=6)
        CTkToolTip(self.btn_ai_dissolve, "🤖 [Сценарий А] Запустить ИИ для интеллектуального разбора и распределения запросов из групп «разное».")

        self.btn_ai_intents = ctk.CTkButton(
            act_row2, text="🏷 Интенты (AI)",
            fg_color="#fd7e14", hover_color="#d9660c",
            command=self.open_ai_intents_modal, height=32, width=120
        )
        self.btn_ai_intents.pack(side="left", padx=4)
        CTkToolTip(self.btn_ai_intents, "🏷️ [Сценарий В] Классифицировать видео-интенты запросов (How-to, Обзор, Геймплей, Шоу) в 1-2 потока.")

        self.btn_ai_regex = ctk.CTkButton(
            act_row2, text="⚡ Создать RegEx",
            fg_color="#20c997", hover_color="#17a57b",
            command=self.open_ai_regex_modal, height=32, width=130
        )
        self.btn_ai_regex.pack(side="left", padx=4)
        CTkToolTip(self.btn_ai_regex, "⚡ [Сценарий Б] Автоматически сгенерировать точное RegEx-правило на основе текущих запросов и вшить в код.")

        self.btn_sc_fetch = ctk.CTkButton(
            act_row2, text="📈 Позиции",
            fg_color="#6f42c1", hover_color="#59339d",
            command=self.fetch_search_console, height=32, width=110
        )
        self.btn_sc_fetch.pack(side="left", padx=4)
        CTkToolTip(self.btn_sc_fetch,
                   "Подтянуть из Яндекс.Вебмастера и Google Search Console реальные позиции, "
                   "показы и клики по вашим запросам.\n\nЭто официальные API вашего же сайта — "
                   "бесплатно и без парсинга выдачи. Токены задаются во вкладке «Настройки».\n\n"
                   "После загрузки колонки попадут в выгрузку, а в XLSX появится лист "
                   "«Видимость по рубрикам».")

        # Экспорт
        self.btn_exp_csv = ctk.CTkButton(
            act_row2, text="📥 Экспорт в CSV",
            fg_color="#17a2b8", hover_color="#138496",
            font=ctk.CTkFont(weight="bold"),
            command=self.export_csv, height=36, width=150
        )
        self.btn_exp_csv.pack(side="right", padx=(4, 0))
        CTkToolTip(self.btn_exp_csv, "Экспортировать сгруппированные запросы в CSV (UTF-8).")

        self.btn_exp_xlsx = ctk.CTkButton(
            act_row2, text="💾 ВЫГРУЗИТЬ РЕЗУЛЬТАТ (XLSX)",
            fg_color="#28a745", hover_color="#218838",
            font=ctk.CTkFont(weight="bold"),
            command=self.export_xlsx, height=36, width=190
        )
        self.btn_exp_xlsx.pack(side="right", padx=4)
        CTkToolTip(self.btn_exp_xlsx, "Экспортировать результаты в Excel (.xlsx) с листами «Запросы» и «Структура».")

        # Двухколоночный контейнер
        self.frame_results_split = ctk.CTkFrame(self.tab_results, fg_color="transparent")
        self.frame_results_split.pack(fill="both", expand=True, padx=10, pady=5)

        # Делитель панелей задаём СЕТКОЙ с одинаковой группой uniform, а не pack.
        # При pack(side="left"/"right") ширину панелей определял запрос виджетов:
        # ширина ttk.Treeview = сумма ширин её колонок, и левая панель, упакованная
        # первой, забирала себе всё, что просила, сплющивая правую в полоску.
        # С сеткой доли фиксированы и от ширины колонок больше не зависят.
        self.frame_results_split.grid_rowconfigure(0, weight=1)
        self.frame_results_split.grid_columnconfigure(0, weight=11, uniform="results_split")
        self.frame_results_split.grid_columnconfigure(1, weight=9, uniform="results_split")

        # --- Левая панель: Дерево рубрик ---
        self.frame_tree_container = ctk.CTkFrame(self.frame_results_split)
        self.frame_tree_container.grid(row=0, column=0, sticky="nsew", padx=(0, 5))

        # Шапка над деревом: Заголовок + Кнопки фильтра динамики + Кнопки Свернуть/Развернуть
        tree_head_bar = ctk.CTkFrame(self.frame_tree_container, fg_color="transparent")
        tree_head_bar.pack(fill="x", padx=8, pady=(6, 4))
        # Контейнеры-строки для переносимого ряда фильтров (создаются ДО самих
        # виджетов: иначе они лежали бы выше них в порядке наложения и скрыли бы их).
        tree_head_rows = [ctk.CTkFrame(tree_head_bar, fg_color="transparent", height=1)
                          for _ in range(10)]

        lbl_tree_head = ctk.CTkLabel(
            tree_head_bar,
            text="Рубрики:",
            font=ctk.CTkFont(size=13, weight="bold")
        )

        self.btn_trend_all = ctk.CTkButton(
            tree_head_bar, text="Все", width=44, height=28,
            fg_color="#1f538d", hover_color="#14375e",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.set_trend_filter("all")
        )
        CTkToolTip(self.btn_trend_all, "Показать все рубрики и подрубрики без фильтрации.")

        self.btn_trend_fallen = ctk.CTkButton(
            tree_head_bar, text="📉 Упавшие", width=90, height=28,
            fg_color="#2a2a2a", hover_color="#5a2222", text_color="#ff8888",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.set_trend_filter("fallen")
        )
        CTkToolTip(self.btn_trend_fallen,
                   "Показать только упавшие рубрики и подрубрики (с отрицательной динамикой). "
                   "ВАЖНО: тема оценивается ЦЕЛИКОМ, по сумме трафика всех её видео, — поэтому "
                   "выросшее видео внутри упавшей темы попадёт сюда вместе с ней. Разбивка по "
                   "КАЖДОМУ URL отдельно есть на листе «Индексация по трендам» в XLSX.")

        self.btn_trend_grown = ctk.CTkButton(
            tree_head_bar, text="📈 Выросшие", width=90, height=28,
            fg_color="#2a2a2a", hover_color="#225a2e", text_color="#88ff88",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.set_trend_filter("grown")
        )
        CTkToolTip(self.btn_trend_grown,
                   "Показать только выросшие рубрики и подрубрики (с положительной динамикой). "
                   "ВАЖНО: тема оценивается ЦЕЛИКОМ, по сумме трафика всех её видео, — поэтому "
                   "упавшее видео внутри выросшей темы попадёт сюда вместе с ней. Разбивка по "
                   "КАЖДОМУ URL отдельно есть на листе «Индексация по трендам» в XLSX.")

        self.btn_trend_zero = ctk.CTkButton(
            tree_head_bar, text="⚪ Нулевые", width=82, height=28,
            fg_color="#2a2a2a", hover_color="#444444", text_color="#dddddd",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.set_trend_filter("zero")
        )
        CTkToolTip(self.btn_trend_zero, "Показать темы с 0 просмотров во всех периодах (спящий спрос / нулевой трафик).")

        self.btn_trend_flat = ctk.CTkButton(
            tree_head_bar, text="➖ Без изменений", width=120, height=28,
            fg_color="#2a2a2a", hover_color="#444455", text_color="#bbbbdd",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.set_trend_filter("flat")
        )
        CTkToolTip(self.btn_trend_flat,
                   "Показать темы, у которых трафик ЕСТЬ, но он не изменился между выбранными периодами "
                   "(динамика 0.0%). Раньше такие темы не попадали ни в один из фильтров и пропадали "
                   "из подсчётов — из-за этого сумма «Выросшие + Упавшие + Нулевые» не сходилась с общим числом.")

        self.btn_trend_awake = ctk.CTkButton(
            tree_head_bar, text="🆕 С нуля", width=80, height=28,
            fg_color="#2a2a2a", hover_color="#225a5a", text_color="#88dddd",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self.set_trend_filter("awake")
        )
        CTkToolTip(self.btn_trend_awake,
                   "Показать ВИДЕО, у которых в базовом периоде было 0 просмотров, а в целевом "
                   "стало больше 0 («проснулись»). Каждое видео оценивается само по себе, а не по "
                   "сумме темы: в дереве остаются подрубрики, где есть хоть одно такое видео, и в "
                   "них — только такие видео (их число и их трафик); справа — только они.\n\n"
                   "Это отдельный срез, в сумму «Выросшие + Упавшие + Нулевые + Без изменений» он не "
                   "входит. Выгрузка с этим фильтром содержит ровно эти видео; полный список есть "
                   "и на листе «С нуля (видео)» обычной выгрузки.")

        self.cb_show_mau = ctk.CTkCheckBox(
            tree_head_bar, text="MAU", width=60,
            command=self.toggle_mau_view)
        CTkToolTip(self.cb_show_mau,
                   "Показывать вместо просмотров оценку MAU (просмотры × коэффициент, "
                   "по умолчанию 0,61).\n\nОтдельными колонками MAU не выводится, чтобы не "
                   "удваивать ширину таблицы: переключатель меняет цифры в тех же столбцах, "
                   "а в заголовках появляется пометка «MAU».\n\nВажно: MAU по рубрике — это "
                   "ОЦЕНКА, пропорциональная раскладка общего MAU. Настоящий MAU не "
                   "складывается: один человек заходит в несколько тем. Итог совпадает с "
                   "отчётом, разбивка по темам — приближение.\n\nКоэффициент задаётся во "
                   "вкладке «Настройки».")

        # Правая группа («Развернуть» / «Свернуть») — одним блоком: ряд фильтров
        # переносится по реальной ширине панели (см. _setup_flow_bar), и группа
        # не должна разваливаться на части при переносе.
        tree_right_box = ctk.CTkFrame(tree_head_bar, fg_color="transparent")

        self.btn_expand_all = ctk.CTkButton(
            tree_right_box, text="⊞ Развернуть", width=95, height=28,
            fg_color="#333333", hover_color="#444444",
            command=self.expand_all_tree
        )
        self.btn_expand_all.pack(side="left", padx=2)
        CTkToolTip(self.btn_expand_all, "Развернуть все рубрики в дереве.")

        self.btn_collapse_all = ctk.CTkButton(
            tree_right_box, text="⊟ Свернуть", width=85, height=28,
            fg_color="#333333", hover_color="#444444",
            command=self.collapse_all_tree
        )
        self.btn_collapse_all.pack(side="left", padx=(2, 0))
        CTkToolTip(self.btn_collapse_all, "Свернуть все рубрики в дереве.")

        # Ряд сам переносится на вторую строку, если панель узкая (13-дюймовый
        # ноутбук, масштаб Windows 125-150 %): раньше чекбокс MAU и кнопки
        # «Развернуть/Свернуть» просто уходили за правый край и обрезались.
        self._setup_flow_bar(
            tree_head_bar, tree_head_rows,
            [lbl_tree_head, self.btn_trend_all, self.btn_trend_fallen, self.btn_trend_grown,
             self.btn_trend_zero, self.btn_trend_flat, self.btn_trend_awake, self.cb_show_mau],
            right_item=tree_right_box,
            pads={id(lbl_tree_head): (2, 6), id(self.cb_show_mau): (14, 2)})

        # Панель выбора сравниваемых периодов динамики
        self.tree_period_bar = ctk.CTkFrame(self.frame_tree_container, fg_color="transparent")
        self.tree_period_bar.pack(fill="x", padx=8, pady=(0, 4))

        self.lbl_dyn_select = ctk.CTkLabel(
            self.tree_period_bar,
            text="Сравнение:",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#aaaaaa"
        )
        self.lbl_dyn_select.pack(side="left", padx=(2, 6))

        self.combo_period_target = ctk.CTkOptionMenu(
            self.tree_period_bar,
            values=["-"],
            width=130,
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#222222",
            button_color="#333333",
            button_hover_color="#444444",
            command=self._on_period_changed
        )
        self.combo_period_target.pack(side="left", padx=(0, 4))
        CTkToolTip(self.combo_period_target, "Целевой период (что сравниваем, например visits_july).")

        self.lbl_dyn_to = ctk.CTkLabel(
            self.tree_period_bar,
            text="к",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#888888"
        )
        self.lbl_dyn_to.pack(side="left", padx=(0, 4))

        self.combo_period_base = ctk.CTkOptionMenu(
            self.tree_period_bar,
            values=["-"],
            width=130,
            height=26,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#222222",
            button_color="#333333",
            button_hover_color="#444444",
            command=self._on_period_changed
        )
        self.combo_period_base.pack(side="left", padx=(0, 6))
        CTkToolTip(self.combo_period_base, "Базовый период (с чем сравниваем, например visits_may или visits_june).\nФормула: (Целевой - Базовый) / Базовый × 100%")

        self.lbl_dyn_formula_hint = ctk.CTkLabel(
            self.tree_period_bar,
            text="",
            font=ctk.CTkFont(size=11),
            text_color="#17a2b8"
        )
        self.lbl_dyn_formula_hint.pack(side="left", padx=(4, 0))

        tree_bar = ttk.Scrollbar(self.frame_tree_container, orient="vertical")
        self.res_tree = ttk.Treeview(
            self.frame_tree_container,
            style="Dark.Treeview",
            columns=("count",),
            show="tree headings",
            selectmode="browse",
            yscrollcommand=tree_bar.set
        )
        tree_bar.config(command=self.res_tree.yview)
        tree_bar.pack(side="right", fill="y")

        # --- Строка ИТОГО под деревом ---
        # Отдельная таблица в одну строку, а не узел внутри дерева: узел уезжал бы
        # при сортировке, его можно было бы утащить мышью, а выделение полезло бы
        # искать такую рубрику в структуре и не нашло. Отдельный виджет ничего
        # из этого не задевает, но цифры стоят ровно под своими колонками.
        self.total_tree = ttk.Treeview(
            self.frame_tree_container,
            style="Dark.Treeview",
            columns=("count",),
            show="tree",            # колонки есть, строка заголовков не нужна
            selectmode="none",
            height=1
        )
        self.total_tree.tag_configure("total_row", background="#22303f", foreground="#ffffff")
        self.total_tree.tag_configure("total_pos", background="#22303f", foreground="#38d39f")
        self.total_tree.tag_configure("total_neg", background="#22303f", foreground="#ff6b6b")

        # Горизонтальная прокрутка: колонок бывает больше, чем влезает по ширине.
        # Одна полоса двигает и дерево, и строку ИТОГО — иначе они разъедутся.
        def _xview_both(*args):
            self.res_tree.xview(*args)
            try:
                self.total_tree.xview(*args)
            except Exception:
                pass

        tree_hbar = ttk.Scrollbar(self.frame_tree_container, orient="horizontal",
                                  command=_xview_both)

        def _on_xscroll(first, last):
            tree_hbar.set(first, last)
            try:
                self.total_tree.xview_moveto(float(first))
            except Exception:
                pass

        self.res_tree.configure(xscrollcommand=_on_xscroll)

        # Порядок упаковки важен: полоса прокрутки в самый низ, над ней ИТОГО,
        # остальное место забирает дерево
        tree_hbar.pack(side="bottom", fill="x")
        self.total_tree.pack(side="bottom", fill="x", padx=2, pady=(0, 2))
        self.res_tree.pack(fill="both", expand=True, padx=2, pady=(2, 0))

        # Ширины колонок ИТОГО подтягиваем за деревом: и при перестроении колонок,
        # и когда пользователь тянет границу мышью
        self.res_tree.bind("<Configure>", lambda e: self._sync_total_columns(), add="+")
        self.res_tree.bind("<ButtonRelease-1>", lambda e: self._sync_total_columns(), add="+")

        self.res_tree.heading("#0", text="Название рубрики / подрубрики")
        self.res_tree.heading("count", text="Запросов")
        self.res_tree.column("#0", width=380, minwidth=240)
        self.res_tree.column("count", width=90, minwidth=70, anchor="center")
        self.res_tree.bind("<<TreeviewSelect>>", self.on_tree_select)
        self.res_tree.bind("<Double-1>", self._on_tree_double_click)
        self.res_tree.bind("<Button-3>", self.show_tree_context_menu)
        # подсветка цели при перетаскивании и цветовая индикация динамики
        self.res_tree.tag_configure("dnd_hover", background="#2f6f4f")
        self.res_tree.tag_configure("dyn_pos", foreground="#38d39f")
        self.res_tree.tag_configure("dyn_neg", foreground="#ff6b6b")
        self.res_tree.tag_configure("dyn_zero", foreground="#f0f0f0")

        # --- Правая панель: Список запросов ---
        self.frame_queries_container = ctk.CTkFrame(self.frame_results_split)
        self.frame_queries_container.grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        self.lbl_right_title = ctk.CTkLabel(
            self.frame_queries_container,
            text="Запросы подрубрики (выберите категорию слева):",
            font=ctk.CTkFont(size=13, weight="bold")
        )
        self.lbl_right_title.pack(anchor="w", padx=10, pady=(8, 4))

        # Поле поиска/фильтрации
        self.entry_filter = ctk.CTkEntry(
            self.frame_queries_container,
            placeholder_text="🔍 Быстрый поиск в текущей подрубрике...",
            height=28
        )
        self.entry_filter.pack(fill="x", padx=10, pady=(0, 6))
        self.entry_filter.bind("<KeyRelease>", self._on_filter_key)
        CTkToolTip(self.entry_filter, "Мгновенная фильтрация запросов текущей подрубрики по ключевому слову.")

        qlist_bar = ttk.Scrollbar(self.frame_queries_container, orient="vertical")
        self.query_tree = ttk.Treeview(
            self.frame_queries_container,
            style="Dark.Treeview",
            columns=("query", "intent"),
            show="headings",
            selectmode="extended",
            yscrollcommand=qlist_bar.set
        )
        qlist_bar.config(command=self.query_tree.yview)
        qlist_bar.pack(side="right", fill="y")
        qlist_hbar = ttk.Scrollbar(self.frame_queries_container, orient="horizontal",
                                   command=self.query_tree.xview)
        self.query_tree.configure(xscrollcommand=qlist_hbar.set)
        qlist_hbar.pack(side="bottom", fill="x")
        self.query_tree.pack(fill="both", expand=True, padx=2, pady=2)

        self.query_tree.heading("query", text="Текст поискового запроса")
        self.query_tree.heading("intent", text="Видео-Интент")
        self.query_tree.column("query", width=340)
        self.query_tree.column("intent", width=140, anchor="center")

        # Раскраска строк по динамике (та же палитра, что и у дерева слева)
        self.query_tree.tag_configure("dyn_pos", foreground="#38d39f")
        self.query_tree.tag_configure("dyn_neg", foreground="#ff6b6b")
        self.query_tree.tag_configure("dyn_zero", foreground="#f0f0f0")

        # Копирование строк (Ctrl+C), контекстное меню (ПКМ) и открытие ссылки (2 клика)
        self.query_tree.bind("<Button-3>", self.show_query_context_menu)
        self.query_tree.bind("<Control-c>", self.copy_query_selection)
        self.query_tree.bind("<Double-1>", lambda e: self.open_query_link(self.query_tree.identify_row(e.y)))

        # Перетаскивание мышью: подрубрику -> на рубрику/подрубрику,
        # выделенные запросы -> на подрубрику.
        self._setup_dnd()
        lbl_dnd_hint = ctk.CTkLabel(
            self.frame_queries_container if hasattr(self, "frame_queries_container") else self.tab_results,
            text="Можно перетаскивать мышью: подрубрику — на рубрику, выделенные запросы — на подрубрику.",
            font=ctk.CTkFont(size=11), text_color="#8a8a8a", wraplength=420, justify="left"
        )
        lbl_dnd_hint.pack(anchor="w", padx=10, pady=(2, 6))

        # Сводка результатов внизу
        self.lbl_results_summary = ctk.CTkLabel(
            self.tab_results,
            text="Результаты не сформированы.",
            font=ctk.CTkFont(size=12),
            text_color="#888888",
            justify="left"
        )
        self.lbl_results_summary.pack(anchor="w", padx=12, pady=(5, 8))

    def show_tree_context_menu(self, event):
        item = self.res_tree.identify_row(event.y)
        if not item:
            return
        self.res_tree.selection_set(item)
        self.on_tree_select()

        menu = tk.Menu(self, tearoff=0, bg="#222222", fg="#ffffff", activebackground="#1f538d", activeforeground="#ffffff")
        menu.add_command(label="✏️ Переименовать", command=self.rename_sub_dialog)
        menu.add_command(label="🤖 Разобрать эту группу через ИИ", command=self.open_ai_dissolve_modal)
        menu.add_command(label="⚡ Создать RegEx-правило для этой темы", command=self.open_ai_regex_modal)
        menu.add_separator()
        menu.add_command(label="📂 Переместить подрубрику", command=self.move_sub_dialog)
        menu.add_command(label="🔗 Объединить с другой подрубрикой", command=self.merge_dialog)
        # tk.Menu остаётся дочерним виджетом окна навсегда: за рабочий день
        # правых кликов накапливались сотни живых меню. Уничтожаем после закрытия.
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            self.after(100, menu.destroy)

    def _query_tree_header_labels(self):
        """Заголовки правого списка запросов в том же порядке колонок, что и
        в _apply_tree_columns (без стрелочек сортировки) — нужны для копирования
        строк с шапкой таблицы."""
        labels = ["Текст поискового запроса", "Видео-Интент"]
        labels += [str(name) for name in getattr(self, "metric_cols", [])]
        prev_idx, last_idx = self._get_period_indices()
        if prev_idx is not None and last_idx is not None:
            labels.append(f"Δ% ({self.metric_cols[last_idx]} к {self.metric_cols[prev_idx]})")
            labels.append(f"Прирост ({self.metric_cols[last_idx]} - {self.metric_cols[prev_idx]})")
        if getattr(self, "query_url", None):
            labels.append("Ссылка")
        return labels

    def show_query_context_menu(self, event):
        """Правый клик по списку запросов подрубрики: копирование строк и
        открытие ссылки на видео в браузере."""
        row = self.query_tree.identify_row(event.y)
        if row and row not in self.query_tree.selection():
            self.query_tree.selection_set(row)

        has_selection = bool(self.query_tree.selection())
        has_url = bool(getattr(self, "query_url", None))

        menu = tk.Menu(self, tearoff=0, bg="#222222", fg="#ffffff", activebackground="#1f538d", activeforeground="#ffffff")
        if has_selection:
            copy_label = "📋 Копировать выделенное"
        else:
            # Список показывает максимум display_limit строк, а пункт обещал «все»:
            # пользователь вставлял в Excel неполную подрубрику и не знал об этом
            shown = len(self.query_tree.get_children())
            total = getattr(self, "_queries_total_in_view", shown)
            copy_label = ("📋 Копировать все строки (в подрубрике)" if shown >= total
                          else f"📋 Копировать показанные ({shown} из {total})")
        menu.add_command(label=copy_label, command=self.copy_query_selection)
        if has_url:
            menu.add_command(
                label="🌐 Открыть ссылку в браузере",
                command=lambda: self.open_query_link(row),
                state="normal" if row else "disabled"
            )
        # tk.Menu остаётся дочерним виджетом окна навсегда: за рабочий день
        # правых кликов накапливались сотни живых меню. Уничтожаем после закрытия.
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            self.after(100, menu.destroy)

    def copy_query_selection(self, event=None):
        """Копирует выделенные строки списка запросов в буфер обмена (TSV с
        шапкой — вставляется таблицей в Excel/Word). Если ничего не выделено —
        копирует все строки, отображённые сейчас в окне подрубрики/рубрики."""
        if "query_tree" not in self.__dict__:
            return
        items = list(self.query_tree.selection())
        if not items:
            items = list(self.query_tree.get_children())
        if not items:
            self.set_status_text("Нечего копировать: список запросов пуст.")
            return "break" if event else None

        lines = ["\t".join(self._query_tree_header_labels())]
        for iid in items:
            vals = self.query_tree.item(iid, "values")
            lines.append("\t".join(str(v) for v in vals))

        text = "\n".join(lines)
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
        except Exception:
            self.set_status_text("Не удалось скопировать в буфер обмена.")
            return "break" if event else None

        self.set_status_text(f"Скопировано в буфер обмена: {len(items)} строк.")
        return "break" if event else None

    def open_query_link(self, row=None):
        """Открывает ссылку на видео из выбранной строки в браузере по умолчанию."""
        if "query_tree" not in self.__dict__ or not getattr(self, "query_url", None):
            return
        if not row:
            sel = self.query_tree.selection()
            row = sel[0] if sel else None
        if not row:
            self.set_status_text("Выберите строку со ссылкой перед открытием.")
            return
        vals = self.query_tree.item(row, "values")
        url = str(vals[-1]) if vals else ""
        if not url or not url.startswith(("http://", "https://")):
            self.set_status_text("В этой строке нет корректной ссылки.")
            return
        try:
            webbrowser.open(url)
            self.set_status_text(f"Открываю ссылку: {url}")
        except Exception as e:
            self.set_status_text(f"Не удалось открыть ссылку: {e}")

    # =================================================================
    #  ЗАПУСК КЛАСТЕРИЗАЦИИ
    # =================================================================
    def start_clustering(self):
        if self.df_in is None or len(self.df_in) == 0:
            return
        if self.is_clustering:
            return
        if getattr(self, "is_loading_files", False):
            # Иначе кластеризация стартует по половине файлов, а дочитавшийся
            # загрузчик следом подменит датасет и собьёт индикатор выполнения
            messagebox.showinfo("Загрузка файлов",
                                "Файлы ещё читаются. Дождитесь окончания загрузки "
                                "и запустите кластеризацию заново — иначе часть "
                                "запросов не попадёт в расчёт.")
            return
        if getattr(self, "is_computing_markers", False):
            # Расчёт маркеров читает source_out/metric_cols в фоне; новая
            # кластеризация подменила бы их посреди чтения (v1.17.3)
            messagebox.showinfo("Занято", "Идёт расчёт маркеров тематик. Дождитесь его "
                                          "окончания и запустите кластеризацию заново.")
            return
        if self.is_exporting or self.is_session_io:
            # Кластеризация в конце подменяет self.metric_cols/self.query_url/
            # self.source_out — те самые поля, которые в это же время читает
            # фоновый воркер экспорта/сохранения сессии. Раньше это могло
            # уронить экспорт с IndexError или подложить в файл данные не по
            # той структуре.
            messagebox.showinfo("Занято", "Дождитесь окончания экспорта/сохранения "
                                          "сессии и запустите кластеризацию заново.")
            return

        self.is_clustering = True
        self.btn_run.configure(state="disabled", text="Выполняется кластеризация...")
        self.lbl_task.configure(text="Задача: Идет расчет кластеризации...", text_color="#17a2b8")
        self.progress_bar.configure(mode="indeterminate")
        self.progress_bar.start()

        G.USE_EMBEDDINGS = bool(self.cb_embed.get())
        prof_label = self.combo_profile.get()
        if prof_label.startswith("English"):
            G.PROFILE = "en"
        elif prof_label.startswith("Названия"):
            G.PROFILE = "titles"
        else:
            G.PROFILE = "queries"
        G.KEEP_DUPLICATES = bool(self.cb_keep_dupes.get())
        G.EMBED_MODEL_DIR = self.entry_embed_dir.get().strip() or G.EMBED_MODEL_DIR
        G.SUB_TARGET = int(self.slider_target.get())
        G.SUB_MAX = int(self.slider_max.get())

        self.log_message("\n" + "="*45)
        self.log_message("🚀 ЗАПУСК КЛАСТЕРИЗАЦИИ")
        self.log_message(f"Входных уникальных запросов: {len(self.df_in):,}")
        self.log_message(f"Эмбеддинги: {G.USE_EMBEDDINGS} | SUB_TARGET: {G.SUB_TARGET} | SUB_MAX: {G.SUB_MAX}")
        self.log_message("="*45)

        def worker():
            old_log = G.log
            G.log = lambda msg="": self.msg_queue.put(("log", str(msg)))
            try:
                out, summ = G.cluster_queries(self.df_in)
                # Сборку структуры (groupby+сортировка, секунды-десятки секунд
                # на больших объёмах) считаем здесь же, в фоновом потоке — не
                # в _on_clustering_success на главном потоке, как раньше.
                # Иначе Tk не обрабатывал события на всё это время, и Windows
                # честно показывал «Не отвечает» сразу после «Кластеризация
                # завершена» (не зависание, просто синхронный расчёт).
                struct_data = self._compute_struct_data(out)
                self.msg_queue.put(("cluster_success", out, summ, struct_data))
            except Exception as e:
                import traceback
                err_text = f"{e}\n\n{traceback.format_exc()}"
                self.msg_queue.put(("cluster_failed", err_text))
            finally:
                G.log = old_log
                # v1.17.3: при исключении посреди cluster_queries два больших
                # DataFrame оставались в модульном словаре до следующего запуска
                G._META_HOLDER.clear()

        threading.Thread(target=worker, daemon=True).start()

    def _on_clustering_success(self, out, summ, struct_data=None):
        self.is_clustering = False
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")
        self.progress_bar.set(1.0)
        self.lbl_task.configure(text="✅ Кластеризация успешно завершена!", text_color="#28a745")
        self.btn_run.configure(state="normal", text=self._btn_run_caption())

        if struct_data is not None:
            self.build_struct_from_precomputed(struct_data)
        else:
            self.build_struct(out)
        self.populate_tree()

        self.tabview.set("2. Результаты и экспорт 📊")
        self.set_status_text("Готово. Результаты готовы для ручной правки и экспорта.")
        self._append_log_text("\n[+] Кластеризация завершена! Результаты отображены во вкладке 2.")

    def _btn_run_caption(self):
        """Подпись кнопки запуска. Отдельным методом, потому что df_in может стать None
        (пользователь очистил список файлов, пока шла кластеризация) — len(None) падал."""
        n = len(self.df_in) if getattr(self, "df_in", None) is not None else 0
        if not n:
            return "▶  Кластеризовать"
        return f"▶  Кластеризовать ({n:,} запросов)".replace(",", " ")

    def _on_clustering_failed(self, err_text):
        self.is_clustering = False
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")
        self.progress_bar.set(0)
        self.lbl_task.configure(text="❌ Ошибка кластеризации", text_color="#dc3545")
        # Текст кнопки тоже возвращаем: раньше она навсегда оставалась
        # «Выполняется кластеризация...» и читалась как «ещё идёт»
        self.btn_run.configure(state="normal", text=self._btn_run_caption())
        self._append_log_text(f"\n[!] ОШИБКА: {err_text}")
        messagebox.showerror("Ошибка кластеризации", err_text[:1500])

    # =================================================================
    #  ОТОБРАЖЕНИЕ РЕЗУЛЬТАТОВ
    # =================================================================
    # =================================================================
    #  ЯДРО ИЗМЕНЕНИЙ СТРУКТУРЫ + ИСТОРИЯ ОТМЕН
    #  Один набор операций для кнопок, контекстного меню и drag-and-drop,
    #  чтобы поведение везде было одинаковым и тестируемым.
    # =================================================================
    def _snapshot(self, label):
        """Запоминает состояние структуры перед изменением (для «Отменить»)."""
        if not hasattr(self, "_history"):
            self._history = []
        snap = OrderedDict((r, OrderedDict((s, list(qs)) for s, qs in subs.items()))
                           for r, subs in self.struct.items())
        self._history.append((label, snap, dict(self.examples)))
        if len(self._history) > 20:          # глубина истории
            self._history.pop(0)
        if hasattr(self, "btn_undo"):
            self.btn_undo.configure(state="normal")

    def undo_last(self):
        if not getattr(self, "_history", None):
            messagebox.showinfo("Отмена", "Отменять нечего.")
            return
        label, snap, examples = self._history.pop()
        self.struct = snap
        self._invalidate_sums()
        self.examples = examples
        self.current_sub = None
        self.populate_tree()
        self._refresh_right_panel()
        if not self._history and hasattr(self, "btn_undo"):
            self.btn_undo.configure(state="disabled")
        self.set_status_text(f"Отменено: {label}.")

    def move_subrubric(self, src_rub, src_sub, dst_rub, snapshot=True):
        """Переносит подрубрику в другую рубрику (при совпадении имён — сливает)."""
        if src_rub == dst_rub or src_sub not in self.struct.get(src_rub, {}):
            return False
        if snapshot:
            self._snapshot(f"перенос «{src_sub}» в «{dst_rub}»")
        self._invalidate_sums()
        qs = self.struct[src_rub].pop(src_sub)
        ex = self.examples.pop((src_rub, src_sub), "")
        if src_sub in self.struct[dst_rub]:
            self.struct[dst_rub][src_sub].extend(qs)
        else:
            self.struct[dst_rub][src_sub] = qs
            self.examples[(dst_rub, src_sub)] = ex
        if not self.struct[src_rub]:
            self.struct[src_rub]["разное"] = []
        self.populate_tree()
        self._refresh_right_panel()
        self.set_status_text(f"Подрубрика «{src_sub}» перемещена в «{dst_rub}».")
        return True

    def merge_subrubric(self, src_rub, src_sub, dst_rub, dst_sub, snapshot=True):
        """Сливает одну подрубрику в другую (в т.ч. между разными рубриками)."""
        if (src_rub, src_sub) == (dst_rub, dst_sub):
            return False
        if src_sub not in self.struct.get(src_rub, {}):
            return False
        if snapshot:
            self._snapshot(f"объединение «{src_sub}» с «{dst_sub}»")
        self._invalidate_sums()
        qs = self.struct[src_rub].pop(src_sub)
        self.examples.pop((src_rub, src_sub), None)
        self.struct[dst_rub].setdefault(dst_sub, []).extend(qs)
        if not self.struct[src_rub]:
            self.struct[src_rub]["разное"] = []
        self.populate_tree()
        self._refresh_right_panel()
        self.set_status_text(f"«{src_sub}» объединена с «{dst_sub}» ({len(qs)} зап.).")
        return True

    def move_queries(self, src_rub, src_sub, dst_rub, dst_sub, queries, snapshot=True):
        """Переносит конкретные запросы между подрубриками."""
        queries = [q for q in queries if q]
        if not queries or (src_rub, src_sub) == (dst_rub, dst_sub):
            return False
        if src_sub not in self.struct.get(src_rub, {}):
            return False
        if snapshot:
            self._snapshot(f"перенос {len(queries)} зап. в «{dst_sub}»")
        self._invalidate_sums()
        # Считаем ПОВТОРЫ через Counter, а не просто множество текстов: если
        # среди перемещаемых несколько строк с одинаковым названием (обычное
        # дело для видео — «Обзор», «Серия 1» и т.п. у разных роликов), проверка
        # "q in qset" убирала бы из источника ВСЕ совпадающие по тексту строки,
        # а не только реально выбранные — лишние экземпляры терялись бесследно.
        to_remove = Counter(queries)
        remaining = []
        for q in self.struct[src_rub][src_sub]:
            if to_remove.get(q, 0) > 0:
                to_remove[q] -= 1
            else:
                remaining.append(q)
        self.struct[src_rub][src_sub] = remaining
        target = self.struct[dst_rub].setdefault(dst_sub, [])
        # v1.17.3: переносим ВСЕ выбранные строки. Раньше здесь стоял фильтр
        # «q not in existing» (против дублей), и если в целевой подрубрике уже
        # было видео с таким же названием («Обзор», «Серия 1»), перенесённое
        # из источника удалялось, а в цель не попадало — строка исчезала из
        # структуры и из выгрузки. В режиме «оставлять дубликаты» одинаковые
        # названия у разных видео — штатная ситуация, их нельзя склеивать.
        target.extend(queries)
        self.populate_tree()
        self._refresh_right_panel()
        self.set_status_text(f"Перенесено запросов: {len(queries)} -> «{dst_sub}».")
        return True

    def rename_subrubric(self, rub, old_sub, new_sub, snapshot=True):
        """Переименовывает подрубрику; если имя занято — сливает с существующей."""
        new_sub = (new_sub or "").strip()
        if not new_sub or new_sub == old_sub or old_sub not in self.struct.get(rub, {}):
            return False
        if snapshot:
            self._snapshot(f"переименование «{old_sub}»")
        self._invalidate_sums()
        if new_sub in self.struct[rub]:
            self.struct[rub][new_sub].extend(self.struct[rub].pop(old_sub))
        else:
            self.struct[rub] = OrderedDict(
                (new_sub if k == old_sub else k, v) for k, v in self.struct[rub].items())
            self.examples[(rub, new_sub)] = self.examples.pop((rub, old_sub), "")
        self.populate_tree()
        if self.current_rub == rub and self.current_sub == old_sub:
            self.current_sub = new_sub
        self._refresh_right_panel()
        self.set_status_text(f"Подрубрика переименована в «{new_sub}».")
        return True

    # =================================================================
    #  DRAG-AND-DROP по дереву
    #  Работает и для подрубрик (тащим узел дерева), и для запросов
    #  (тащим выделение из правого списка на подрубрику/рубрику).
    # =================================================================
    def _setup_dnd(self):
        self._drag = None
        self.res_tree.bind("<ButtonPress-1>", self._dnd_tree_press, add="+")
        self.res_tree.bind("<B1-Motion>", self._dnd_motion, add="+")
        self.res_tree.bind("<ButtonRelease-1>", self._dnd_release, add="+")
        self.query_tree.bind("<ButtonPress-1>", self._dnd_query_press, add="+")
        self.query_tree.bind("<B1-Motion>", self._dnd_motion, add="+")
        self.query_tree.bind("<ButtonRelease-1>", self._dnd_release, add="+")

    def _dnd_tree_press(self, event):
        item = self.res_tree.identify_row(event.y)
        if not item or not self.res_tree.parent(item):
            self._drag = None
            if item:
                self._drag = None
            return
        rub = self.res_tree.item(self.res_tree.parent(item), "text")
        sub = self.res_tree.item(item, "text")
        self._drag = {"kind": "sub", "rub": rub, "sub": sub, "moved": False,
                      "x0": event.x_root, "y0": event.y_root}

    def _dnd_query_press(self, event):
        if not self.current_rub or not self.current_sub:
            self._drag = None
            return
        row = self.query_tree.identify_row(event.y)
        if not row:
            self._drag = None
            return
        sel = list(self.query_tree.selection())
        if row not in sel:
            sel = [row]
        qs = [self.query_tree.item(i, "values")[0] for i in sel]
        self._drag = {"kind": "queries", "rub": self.current_rub, "sub": self.current_sub,
                      "queries": qs, "moved": False,
                      "x0": event.x_root, "y0": event.y_root}

    DND_THRESHOLD = 5   # px: меньше — считаем, что это обычный клик, а не перетаскивание

    def _dnd_clear_hover(self):
        """Снимает подсветку только с ранее подсвеченного узла."""
        prev = getattr(self, "_dnd_hover_item", None)
        self._dnd_hover_item = None
        if not prev:
            return
        try:
            tags = [t for t in (self.res_tree.item(prev, "tags") or ()) if t != "dnd_hover"]
            self.res_tree.item(prev, tags=tags)
        except Exception:
            pass

    def _dnd_motion(self, event):
        d = self._drag
        if not d:
            return
        x_root, y_root = event.x_root, event.y_root
        # Порог: раньше «перетаскиванием» считался первый же пиксель движения, и
        # дрожание руки при обычном клике молча уносило подрубрику в другую рубрику
        if not d["moved"]:
            if (abs(x_root - d.get("x0", x_root)) < self.DND_THRESHOLD
                    and abs(y_root - d.get("y0", y_root)) < self.DND_THRESHOLD):
                return
            d["moved"] = True
            # Текст статуса и курсор ставим ОДИН раз в начале перетаскивания.
            # Раньше это были два обращения к Tcl плюс форматирование строки на
            # каждый пиксель движения мыши.
            n = len(d.get("queries", [])) if d["kind"] == "queries" else 1
            what = f"{n} зап." if d["kind"] == "queries" else f"«{d['sub']}»"
            self.set_status_text(
                f"Перетаскивание: {what} — отпустите на нужной подрубрике или рубрике.")
            self.configure(cursor="hand2")
        # подсветка цели + курсор
        tx = self.res_tree.winfo_rootx(); ty = self.res_tree.winfo_rooty()
        target = None
        if 0 <= x_root - tx <= self.res_tree.winfo_width() and 0 <= y_root - ty <= self.res_tree.winfo_height():
            target = self.res_tree.identify_row(y_root - ty)
        # Перекрашиваем только предыдущий и новый узел: раньше цикл шёл по ВСЕМ узлам
        # дерева на каждое движение мыши (по два обращения к Tcl на узел)
        if target == getattr(self, "_dnd_hover_item", None):
            pass
        else:
            self._dnd_clear_hover()
            if target:
                tags = list(self.res_tree.item(target, "tags") or ()) + ["dnd_hover"]
                self.res_tree.item(target, tags=tags)
                self._dnd_hover_item = target

    def _all_tree_items(self):
        items = []
        for top in self.res_tree.get_children(""):
            items.append(top)
            items.extend(self.res_tree.get_children(top))
        return items

    def _dnd_release(self, event):
        d = self._drag
        self._drag = None
        self.configure(cursor="")
        self._dnd_clear_hover()
        if not d or not d.get("moved"):
            return
        tx = self.res_tree.winfo_rootx(); ty = self.res_tree.winfo_rooty()
        if not (0 <= event.x_root - tx <= self.res_tree.winfo_width()
                and 0 <= event.y_root - ty <= self.res_tree.winfo_height()):
            self.set_status_text("Перетаскивание отменено (курсор вне дерева).")
            return
        target = self.res_tree.identify_row(event.y_root - ty)
        if not target:
            return
        parent = self.res_tree.parent(target)
        t_rub = self.res_tree.item(parent or target, "text")
        t_sub = self.res_tree.item(target, "text") if parent else None

        if d["kind"] == "sub":
            if t_sub is None:                                   # бросили на рубрику
                self.move_subrubric(d["rub"], d["sub"], t_rub)
            elif (t_rub, t_sub) != (d["rub"], d["sub"]):        # бросили на подрубрику
                if messagebox.askyesno("Объединить подрубрики?",
                                       f"Перенести все запросы из «{d['sub']}» в «{t_sub}»\n"
                                       f"и удалить «{d['sub']}»?"):
                    self.merge_subrubric(d["rub"], d["sub"], t_rub, t_sub)
        else:
            if t_sub is None:                                   # на рубрику — в её первую подрубрику
                subs = list(self.struct.get(t_rub, {}).keys())
                if not subs:
                    return
                t_sub = subs[0]
            self.move_queries(d["rub"], d["sub"], t_rub, t_sub, d["queries"])

    def _reset_view_state(self):
        """Сбрасывает всё, что относится к ПРЕДЫДУЩЕМУ набору данных.

        Раньше build_struct заменял только self.struct, а выделение, история
        отмены, интенты, фильтр тренда, поиск и колонки сортировки оставались от
        прошлого файла. Отсюда: «↶ Отменить» восстанавливала структуру чужого
        датасета, диалоги переименования/переноса падали с KeyError по исчезнувшей
        рубрике, а фильтр «Упавшие» оставался включённым на данных без периодов."""
        self.current_rub = None
        self.current_sub = None
        self._history = []
        if hasattr(self, "btn_undo"):
            try:
                self.btn_undo.configure(state="disabled")
            except Exception:
                pass
        self.intents_map = {}
        self.trend_mode = "all"
        self.tree_sort_col = "cnt"
        self.tree_sort_reverse = True
        self.query_sort_col = None
        self.query_sort_reverse = False
        for attr in ("entry_filter",):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.delete(0, "end")
                except Exception:
                    pass
        if hasattr(self, "query_tree"):
            try:
                for item in self.query_tree.get_children():
                    self.query_tree.delete(item)
            except Exception:
                pass
        if hasattr(self, "total_tree"):
            try:
                for item in self.total_tree.get_children():
                    self.total_tree.delete(item)
            except Exception:
                pass
        self.total_sums = []
        self.total_dyn_str = ""
        self._current_raw_queries = []
        if hasattr(self, "lbl_right_title"):
            try:
                self.lbl_right_title.configure(text="Запросы подрубрики (выберите категорию слева):")
            except Exception:
                pass
        if hasattr(self, "btn_trend_all"):
            try:
                self._update_trend_buttons_ui()
            except Exception:
                pass

    @staticmethod
    def _compute_struct_data(out):
        """Чистый расчёт структуры рубрик из готовой таблицы — без обращений
        к self и виджетам, чтобы это можно было безопасно считать в фоновом
        потоке. На больших объёмах (~2 млн строк) это
        groupby+сортировка+вложенный groupby — держится на 15-20+ секунд
        чистого CPU (замерено бенчмарком), и раньше это всегда шло синхронно
        в главном потоке Tk сразу после кластеризации/загрузки сессии — окно
        на это время честно показывало Windows'у «Не отвечает», хотя это
        было не зависание, а просто сам расчёт. Возвращает словарь с
        готовыми данными — build_struct/build_struct_from_precomputed дальше
        просто присваивают их self.*, это уже быстро."""
        struct = OrderedDict()
        examples = {}
        # --- трафик и ссылки для показа в интерфейсе ---
        # Числовые колонки из исходного файла (visits_may/june/july/total и т.п.)
        # запоминаем по каждому тексту, чтобы показывать суммы по подрубрикам
        # и трафик у каждого запроса. Дубликаты одного текста суммируются.
        skip = {"ID рубрики", "ID подрубрики"}
        metric_cols = [c for c in out.columns
                      if c not in skip and pd.api.types.is_numeric_dtype(out[c])]
        query_metrics = {}
        query_url = {}
        # v1.17.4: сколько раз встречается каждое название (только повторяющиеся).
        # Нужно для сумм по подрубрикам: query_metrics хранит трафик ВСЕХ
        # одноимённых видео вместе, и при ручном переносе части из них в другую
        # подрубрику обе получали полную сумму (см. _metric_sums).
        _vc = out["Запрос"].value_counts()
        query_counts = _vc[_vc > 1].to_dict()
        if metric_cols:
            agg = out.groupby("Запрос")[metric_cols].sum()
            query_metrics = {q: tuple(row) for q, row in zip(agg.index, agg.values)}
        url_col = next((c for c in out.columns if str(c).strip().lower() in ("url", "ссылка", "link")), None)
        if url_col:
            # v1.17.3: пустые ячейки → "" (а не строка "nan", которая в
            # правой панели выглядела как адрес и склеивала пустые ссылки)
            query_url = dict(zip(out["Запрос"], out[url_col].fillna("").astype(str)))

        source_out = out.copy()   # исходные строки: свой url и свои просмотры у каждой
        out = out.sort_values(["ID рубрики", "ID подрубрики"])
        for rub, g in out.groupby("Основная рубрика", sort=False):
            sub_od = OrderedDict()
            for sub, gg in g.groupby("Подрубрика", sort=False):
                sub_od[sub] = list(gg["Запрос"].values)
                ex = gg["Пример подрубрики"].iloc[0]
                examples[(rub, sub)] = ex if isinstance(ex, str) else ""
            struct[rub] = sub_od

        return {
            "struct": struct, "examples": examples, "metric_cols": metric_cols,
            "query_metrics": query_metrics, "query_url": query_url, "source_out": source_out,
            "query_counts": query_counts,
        }

    def _apply_struct_data(self, data):
        """Раскладывает уже посчитанное (_compute_struct_data) по self.* и
        обновляет зависящие от структуры виджеты. Сам по себе быстрый —
        тяжёлая часть уже сделана до вызова."""
        self.struct = data["struct"]
        self.examples = data["examples"]
        self.metric_cols = data["metric_cols"]
        self.query_metrics = data["query_metrics"]
        self.query_counts = data.get("query_counts", {})
        self.query_url = data["query_url"]
        self.source_out = data["source_out"]
        self._awake_cache = None         # срез «С нуля» считается заново по новым данным
        self._update_period_combos()
        self._apply_tree_columns()

    def build_struct(self, out):
        """Синхронная сборка структуры: сброс вида + расчёт + применение —
        всё в вызывающем потоке. Держим как есть для мест, где расчёт уже
        известно быстрый или где нет фонового потока под рукой; там, где
        объём может быть большим (кластеризация, загрузка сессии), расчёт
        (_compute_struct_data) вызывается ЗАРАНЕЕ в фоновом потоке, а сюда
        на главный поток передаётся уже готовый результат — см.
        build_struct_from_precomputed."""
        self._reset_view_state()
        self._invalidate_sums()
        self._apply_struct_data(self._compute_struct_data(out))

    def build_struct_from_precomputed(self, data):
        """Тот же build_struct, но без пересчёта — data уже посчитана
        _compute_struct_data в фоновом потоке. Экономит секунды-десятки
        секунд синхронного зависания интерфейса на больших объёмах."""
        self._reset_view_state()
        self._invalidate_sums()
        self._apply_struct_data(data)

    def _invalidate_sums(self):
        """Сбрасывает кэш сумм по подрубрикам. Вызывается ВЕЗДЕ, где меняется
        структура — полный сброс, чтобы кэш физически не мог устареть."""
        self._sums_cache = {}

    def _metric_sums_cached(self, rub, sub, queries):
        """Суммы по подрубрике с кэшем.

        Раньше populate_tree пересуммировал ВЕСЬ датасет на каждый клик по
        заголовку колонки, на каждое переключение фильтра и на каждую смену
        периода: 0,3 с при 500 тыс. запросов, и так на каждый клик."""
        # Кэш обслуживает ТОЛЬКО главный поток (дерево на экране). Фоновые
        # воркеры (экспорт, сохранение сессии) работают по СНИМКУ структуры и
        # считают честно, мимо кэша.
        #
        # Иначе получалось так: ключ кэша — (рубрика, подрубрика), сам список
        # запросов в ключ не входит. Воркер экспорта звал эту же функцию со
        # своим — уже устаревшим к тому моменту — снимком и писал результат в
        # общий кэш. Пользователь во время выгрузки перетаскивал запросы,
        # _invalidate_sums() честно чистил кэш, дерево пересчитывалось верно,
        # а следом воркер клал туда суммы ДО переноса. На экране (и в
        # следующем отчёте) висели старые цифры до первой же правки структуры.
        if threading.current_thread() is not threading.main_thread():
            return self._metric_sums(queries)

        cache = getattr(self, "_sums_cache", None)
        if cache is None:
            cache = self._sums_cache = {}
        key = (rub, sub)
        val = cache.get(key)
        if val is None:
            val = self._metric_sums(queries)
            cache[key] = val
        return val

    def _metric_sums(self, queries):
        """Суммы трафика по списку запросов (в порядке self.metric_cols)."""
        n = len(self.metric_cols)
        if not n:
            return []
        totals = [0] * n
        qm = self.query_metrics
        # ВАЖНО: в query_metrics трафик уже просуммирован по всем дубликатам текста,
        # поэтому по списку идём по УНИКАЛЬНЫМ запросам — иначе дубли считались бы дважды.
        qc = getattr(self, "query_counts", None) or {}
        # v1.17.4: если часть одноимённых видео вручную перенесли в другую
        # подрубрику, в query_metrics всё равно лежит трафик ВСЕХ копий, и обе
        # подрубрики прибавляли его целиком (итоги под деревом и тренд
        # завышались). Теперь подрубрика получает долю по числу своих копий:
        # суммы по всем подрубрикам в точности дают общий трафик названия.
        # Пока все копии лежат вместе (как сразу после кластеризации), доля = 1
        # и цифры не меняются. Доля поровну, а не по трафику каждой строки:
        # у структуры нет идентификаторов строк.
        own = Counter(q for q in queries if q in qc) if qc else None
        for q in set(queries):
            v = qm.get(q)
            if v:
                k = 1.0
                if own:
                    c = own.get(q)
                    if c:
                        total = qc[q]
                        k = min(c, total) / total
                if k == 1.0:
                    for i in range(n):
                        totals[i] += v[i]
                else:
                    for i in range(n):
                        totals[i] += v[i] * k
        return totals

    def _update_period_combos(self):
        """Обновляет значения в выпадающих списках периодов (целевой и базовый)."""
        if not hasattr(self, "combo_period_target") or not hasattr(self, "combo_period_base"):
            return
        if not getattr(self, "metric_cols", None) or len(self.metric_cols) < 2:
            self.combo_period_target.configure(values=["-"], state="disabled")
            self.combo_period_target.set("-")
            self.combo_period_base.configure(values=["-"], state="disabled")
            self.combo_period_base.set("-")
            self._update_dyn_formula_hint()
            self.selected_target_col = None
            self.selected_base_col = None
            return

        # Исключаем служебные колонки итогов: 'total', 'итог', 'всего', 'sum', 'запросов'
        period_cols = [
            c for c in self.metric_cols
            if not any(k in str(c).lower() for k in ("total", "итог", "всего", "sum", "запросов"))
        ]
        if len(period_cols) < 2:
            period_cols = list(self.metric_cols)

        self.combo_period_target.configure(values=period_cols, state="normal")
        self.combo_period_base.configure(values=period_cols, state="normal")

        # Если уже были выбраны подходящие колонки, сохраняем их; иначе ставим дефолты
        if self.selected_target_col in period_cols:
            target = self.selected_target_col
        else:
            target = period_cols[-1]  # последний период (например, visits_july)

        if self.selected_base_col in period_cols and self.selected_base_col != target:
            base = self.selected_base_col
        else:
            # по умолчанию берем первый период (например, visits_may)
            base = period_cols[0] if period_cols[0] != target else period_cols[-2]

        self.selected_target_col = target
        self.selected_base_col = base
        self.combo_period_target.set(target)
        self.combo_period_base.set(base)
        self._update_dyn_formula_hint()

    def _update_dyn_formula_hint(self):
        if not hasattr(self, "lbl_dyn_formula_hint"):
            return
        t = getattr(self, "selected_target_col", None)
        b = getattr(self, "selected_base_col", None)
        if t and b and t != b:
            self.lbl_dyn_formula_hint.configure(text=f"({t} − {b}) / {b}")
        else:
            self.lbl_dyn_formula_hint.configure(text="")

    def _on_period_changed(self, choice=None):
        target = self.combo_period_target.get()
        base = self.combo_period_base.get()
        if target == "-" or base == "-" or target == base:
            if target == base and target != "-":
                messagebox.showwarning("Выбор периодов", "Целевой и базовый периоды не должны совпадать.")
            return
        self.selected_target_col = target
        self.selected_base_col = base
        self._update_dyn_formula_hint()
        self._apply_tree_columns()
        self.populate_tree()
        self.set_status_text(f"Динамика пересчитана: {target} к {base}")

    def _get_period_indices(self):
        """
        Возвращает (prev_idx, last_idx) — индексы базового и целевого периодов в self.metric_cols.
        prev_idx — базовый (с чем сравниваем, знаменатель)
        last_idx — целевой (что сравниваем, текущий)
        """
        if not getattr(self, "metric_cols", None) or len(self.metric_cols) < 2:
            return None, None

        target_col = getattr(self, "selected_target_col", None)
        base_col = getattr(self, "selected_base_col", None)

        if (target_col in self.metric_cols and base_col in self.metric_cols
                and target_col != base_col):
            return self.metric_cols.index(base_col), self.metric_cols.index(target_col)

        # Резервный поиск, если выпадающие списки еще не инициализированы
        non_total = [
            i for i, c in enumerate(self.metric_cols)
            if not any(k in str(c).lower() for k in ("total", "итог", "всего", "sum", "запросов"))
        ]
        if len(non_total) >= 2:
            return non_total[0], non_total[-1]
        elif len(self.metric_cols) >= 2:
            return 0, len(self.metric_cols) - 1
        return None, None

    @staticmethod
    def _flow_plan(widths, avail, right_width=0, gap=8):
        """Чистый расчёт переноса ряда виджетов (без Tk, поэтому проверяется тестом).

        widths — полные ширины элементов по порядку (с отступами), avail — доступная
        ширина панели, right_width — ширина правой группы (0, если её нет).
        Возвращает (rows, right_pos): rows — список строк, каждая — список индексов
        элементов; right_pos — ('same', row) если правая группа помещается справа в
        одной из строк (последней), ('new', row) если ей нужна своя строка, None —
        группы нет. Элемент шире всей панели всё равно занимает свою строку целиком
        (обрезать его нечем, но и соседей он не выталкивает)."""
        rows = [[]]
        x = 0
        for i, w in enumerate(widths):
            if rows[-1] and x + w > avail:
                rows.append([])
                x = 0
            rows[-1].append(i)
            x += w
        if not right_width:
            return rows, None
        if x + gap + right_width <= avail:
            return rows, ("same", len(rows) - 1)
        return rows, ("new", len(rows))

    def _setup_flow_bar(self, bar, row_frames, items, right_item=None, pads=None):
        """Раскладывает items по строкам внутри bar так, чтобы ничего не выходило за
        правый край: если не помещается, ряд переносится. Ширина берётся у самих
        виджетов (winfo_reqwidth), а не из констант, поэтому масштаб Windows,
        шрифты и ширина окна учитываются сами. Пересчёт идёт на каждое изменение
        ширины панели; раскладка перестраивается, только если она изменилась.

        row_frames — заранее созданные (ДО виджетов ряда, иначе они перекроют
        виджеты) пустые контейнеры-строки; каждая строка независима от других
        (общая сетка колонок для этого не годится: колонка берёт ширину самого
        широкого элемента из ЛЮБОЙ строки, и строки раздувают друг друга).
        Виджеты переносятся между строками через pack(in_=...).
        pads — {id(виджета): (слева, справа)}; по умолчанию (2, 2).
        right_item — правая группа (прижимается к правому краю последней строки,
        либо занимает отдельную строку, если рядом не помещается)."""
        pads = pads or {}
        state = {"sig": None}

        def pad_of(w):
            return pads.get(id(w), (2, 2))

        def width_of(w):
            try:
                l, r = pad_of(w)
                return w.winfo_reqwidth() + l + r
            except Exception:
                return 0

        def relayout(event=None):
            try:
                avail = bar.winfo_width()
            except Exception:
                return
            if avail <= 1:
                return           # вкладка ещё не показана, ширины нет
            widths = [width_of(w) for w in items]
            rw = width_of(right_item) if right_item is not None else 0
            rows, right_pos = self._flow_plan(widths, avail, rw)
            if len(rows) + (1 if right_pos and right_pos[0] == "new" else 0) > len(row_frames):
                return           # строк не хватает (окно «в полоску») — оставляем как есть
            sig = (tuple(tuple(r) for r in rows), right_pos)
            if sig == state["sig"]:
                return
            state["sig"] = sig
            for w in list(items) + ([right_item] if right_item is not None else []):
                try:
                    w.pack_forget()
                except Exception:
                    pass
            for rf in row_frames:
                try:
                    rf.pack_forget()
                except Exception:
                    pass
            used = len(rows) + (1 if right_pos and right_pos[0] == "new" else 0)
            for r in range(used):
                row_frames[r].pack(fill="x", anchor="w")
            if right_item is not None:
                target = row_frames[right_pos[1]]
                right_item.pack(in_=target, side="right")
            for ri, row in enumerate(rows):
                for idx in row:
                    w = items[idx]
                    l, r = pad_of(w)
                    w.pack(in_=row_frames[ri], side="left", padx=(l, r), pady=2)

        bar.bind("<Configure>", relayout, add="+")
        # первичная раскладка в одну строку (пока ширина неизвестна); настоящая
        # приходит с первым <Configure>, когда вкладка показана
        row_frames[0].pack(fill="x", anchor="w")
        if right_item is not None:
            right_item.pack(in_=row_frames[0], side="right")
        for w in items:
            l, r = pad_of(w)
            w.pack(in_=row_frames[0], side="left", padx=(l, r), pady=2)
        try:
            bar.after(100, relayout)
        except Exception:
            pass

    def _calc_dynamics(self, prev_val, last_val):
        """
        Вычисляет относительную динамику (pct_num, pct_str, tag).
        pct_num: число с плавающей точкой (для сортировки и фильтрации).
        pct_str: форматированная строка (+21.9%, -15.4%, +NEW (+100%), 0.0%, «—»).
        tag: 'dyn_pos' (>0), 'dyn_neg' (<0), 'dyn_zero' (==0).

        ЕДИНАЯ точка расчёта: её же используют оба экспортных пути, чтобы на экране
        и в файле не расходились цифры. Нечисловые и NaN-значения дают прочерк —
        раньше NaN проскакивал проверку «== 0» и в Excel печаталось «nan%».
        """
        try:
            prev_val = float(prev_val)
            last_val = float(last_val)
        except (TypeError, ValueError):
            return 0.0, "—", "dyn_zero"
        if pd.isna(prev_val) or pd.isna(last_val):
            return 0.0, "—", "dyn_zero"
        if prev_val == 0:
            if last_val > 0:
                return 100.0, "+NEW (+100%)", "dyn_pos"
            return 0.0, "0.0%", "dyn_zero"
        pct = ((last_val - prev_val) / prev_val) * 100.0
        if round(pct, 1) == 0:
            # иначе изменение в сотые доли печаталось как «-0.0%»
            return 0.0, "0.0%", "dyn_zero"
        if pct > 0:
            return pct, f"+{pct:.1f}%", "dyn_pos"
        return pct, f"{pct:.1f}%", "dyn_neg"

    def _classify_subrubric_tag(self, sums, prev_idx, last_idx):
        """ЕДИНАЯ точка классификации подрубрики на один из четырёх сегментов
        тренда: 'zero' (трафика нет вообще ни в одном периоде), 'grown' /
        'fallen' (значимая динамика между базовым и целевым периодом), 'flat'
        (трафик есть, но динамика между ними равна 0.0%). Возвращает None,
        если периоды не выбраны, а трафик при этом ненулевой — классифицировать
        нечем.

        Эта же функция с v1.16.1 используется листом «Индексация по трендам»
        в выгрузке (через _compute_subrubric_tags), чтобы его сегменты 1:1
        совпадали с тем, что показывают кнопки-фильтры слева — чтобы
        итоги в интерфейсе и выгрузке считались по одной базе. При любой
        будущей правке критериев менять нужно ТОЛЬКО здесь — не в трёх местах
        по отдельности, иначе экран и выгрузка снова разойдутся."""
        if not sums or all(v == 0 for v in sums):
            return "zero"
        if prev_idx is None or last_idx is None or prev_idx >= len(sums) or last_idx >= len(sums):
            return None
        dyn_num, _, _ = self._calc_dynamics(sums[prev_idx], sums[last_idx])
        if dyn_num > 0:
            return "grown"
        if dyn_num < 0:
            return "fallen"
        return "flat"

    @staticmethod
    def _is_awake_from_zero(sums, prev_idx, last_idx):
        """ЕДИНАЯ точка условия «выросло с нуля»: в базовом периоде ровно 0, в
        целевом больше 0. Тот же случай, что в _calc_dynamics даёт «+NEW (+100%)».
        С v1.18.2 кнопка «🆕 С нуля» работает по отдельным видео (_awake_row_mask),
        а это условие по суммам осталось для колонки «Вся подрубрика с нуля» на
        листе «С нуля (темы)»."""
        if prev_idx is None or last_idx is None or not sums:
            return False
        if prev_idx >= len(sums) or last_idx >= len(sums):
            return False
        try:
            prev_v = float(sums[prev_idx])
            last_v = float(sums[last_idx])
        except (TypeError, ValueError):
            return False
        if pd.isna(prev_v) or pd.isna(last_v):
            return False
        return prev_v == 0 and last_v > 0

    def _awake_data(self):
        """Видео, выросшие с нуля, сведённые по названию (как устроено дерево):
        {"counts": {название: сколько таких видео}, "metrics": {название: суммы
        метрик ТОЛЬКО по этим видео}, "urls": {название: ссылка такого видео}}.

        Каждое видео оценивается по СВОИМ просмотрам (строка source_out), а не по
        сумме темы (v1.18.2): по подрубрикам целиком «с нуля»
        на реальной базе почти никого нет. Пустые просмотры = 0 (_awake_row_mask).
        Кэш по выбранным периодам и по объекту source_out (новая кластеризация или
        загрузка сессии дают новый объект). Пустой словарь, если считать не из чего."""
        prev_idx, last_idx = self._get_period_indices()
        src = getattr(self, "source_out", None)
        cols = list(getattr(self, "metric_cols", []) or [])
        if prev_idx is None or last_idx is None or src is None or not len(src) or not cols:
            return {}
        col_prev, col_last = cols[prev_idx], cols[last_idx]
        key = (id(src), len(src), tuple(cols), col_prev, col_last)
        cached = getattr(self, "_awake_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        if col_prev not in src.columns or col_last not in src.columns or "Запрос" not in src.columns:
            return {}
        mask = self._awake_row_mask(src, col_prev, col_last)
        res = {"counts": {}, "metrics": {}, "urls": {}}
        if mask.any():
            sub = src.loc[mask]
            res["counts"] = sub["Запрос"].value_counts().to_dict()
            present = [c for c in cols if c in sub.columns]
            num = sub[present].apply(pd.to_numeric, errors="coerce").fillna(0)
            num.insert(0, "Запрос", sub["Запрос"].to_numpy())
            agg = num.groupby("Запрос", sort=False)[present].sum()
            for q, row in zip(agg.index, agg.values):
                d = dict(zip(present, row))
                res["metrics"][q] = tuple(float(d.get(c, 0.0)) for c in cols)
            url_col = next((c for c in sub.columns
                            if str(c).strip().lower() in ("url", "ссылка", "link")), None)
            if url_col:
                res["urls"] = dict(zip(sub["Запрос"], sub[url_col].fillna("").astype(str)))
        self._awake_cache = (key, res)
        return res

    def _awake_alloc(self, base=None):
        """Срез «С нуля» по всей структуре за один проход:
        {(рубрика, подрубрика): (список названий, суммы метрик)}.

        Видео с нуля раздаются по подрубрикам по названию: в подрубрику идёт
        столько копий названия, сколько их там лежит, но всего не больше, чем
        таких видео у названия (остаток уходит следующей подрубрике по порядку
        дерева). Так общий счёт видео в срезе всегда равен числу видео с нуля,
        даже если одноимённые видео разнесены по разным подрубрикам вручную.
        Трафик названия делится по числу выданных копий; пока копии названия не
        разнесены (как сразу после кластеризации), всё точно по строкам.

        base — снимок структуры (по умолчанию self.struct). Для self.struct на
        главном потоке результат кэшируется вместе с суммами (сбрасывается при
        любой правке дерева); ключ включает выбранные периоды."""
        n = len(getattr(self, "metric_cols", []) or [])
        use_cache = base is None and threading.current_thread() is threading.main_thread()
        struct = self.struct if base is None else base
        cache = None
        key = None
        if use_cache:
            cache = getattr(self, "_sums_cache", None)
            if cache is None:
                cache = self._sums_cache = {}
            key = ("awake_alloc", self._get_period_indices(),
                   tuple(getattr(self, "metric_cols", []) or []))
            val = cache.get(key)
            if val is not None:
                return val
        data = self._awake_data()
        counts = data.get("counts") or {}
        mets = data.get("metrics") or {}
        res = {}
        if counts:
            left = dict(counts)
            for rub, subs in struct.items():
                for sub, qs in subs.items():
                    own = Counter(q for q in qs if q in left)
                    if not own:
                        continue
                    take = {}
                    for q, c in own.items():
                        t = min(c, left[q])
                        if t > 0:
                            take[q] = t
                            left[q] -= t
                    if not take:
                        continue
                    lst = []
                    seen = Counter()
                    for q in qs:
                        if q in take and seen[q] < take[q]:
                            lst.append(q)
                            seen[q] += 1
                    totals = [0.0] * n
                    for q, t in take.items():
                        v = mets.get(q)
                        if not v:
                            continue
                        k = t / counts[q]
                        for x in range(min(n, len(v))):
                            totals[x] += v[x] * k
                    res[(rub, sub)] = (lst, totals)
        if use_cache:
            cache[key] = res
        return res

    def _awake_view(self, queries, rub=None, sub=None):
        """Срез «С нуля» для одной подрубрики: (список, суммы) из _awake_alloc.
        Без rub/sub (отдельный список вне дерева) — считается по самому списку."""
        n = len(getattr(self, "metric_cols", []) or [])
        if rub is not None and sub is not None:
            return self._awake_alloc().get((rub, sub), ([], [0.0] * n))
        res = self._awake_alloc({"_": {"_": list(queries or [])}})
        return res.get(("_", "_"), ([], [0.0] * n))

    def _view_metrics(self):
        """Метрики по названию для правой панели: в режиме «С нуля» — только по
        видео, выросшим с нуля, иначе — обычные (по всем видео названия)."""
        if getattr(self, "trend_mode", "all") == "awake":
            m = self._awake_data().get("metrics")
            if m:
                return m
        return self.query_metrics

    def _view_urls(self):
        if getattr(self, "trend_mode", "all") == "awake":
            u = self._awake_data().get("urls")
            if u:
                return u
        return getattr(self, "query_url", {}) or {}

    def _awake_filter_queries(self, rub, sub, queries):
        """Список для правой панели с учётом режима «С нуля»."""
        if getattr(self, "trend_mode", "all") != "awake":
            return queries
        return self._awake_view(queries, rub, sub)[0]

    @staticmethod
    def _awake_row_mask(df, col_prev, col_last):
        """Маска строк-видео, выросших с нуля: в базовой колонке 0 (пусто тоже 0 —
        так же считает дерево слева, где пустые просмотры идут как 0), в целевой > 0.
        Единая точка для листов «Выросли с нуля»."""
        prev_v = pd.to_numeric(df[col_prev], errors="coerce").fillna(0)
        last_v = pd.to_numeric(df[col_last], errors="coerce").fillna(0)
        return (prev_v == 0) & (last_v > 0)

    def _build_awake_sheets(self, out_full):
        """Листы выгрузки «С нуля (видео)» и «С нуля (темы)».

        out_full — полная (без фильтра тренда) таблица выгрузки, по строке на видео.
        Возвращает (videos_df, themes_df); (None, None), если нет двух периодов,
        нужных колонок или ни одно видео не выросло с нуля.

        «Видео»: каждое видео, у которого в базовом периоде было 0, а в целевом
        стало больше 0, — со своей рубрикой, ссылкой и всеми метриками, сверху те,
        что набрали больше. «Темы»: по каждой подрубрике, где такие видео есть, —
        сколько их, какая это доля подрубрики, сколько трафика они дали и стала ли с
        нуля подрубрика целиком (по сумме всех её видео).
        Видео, которого в базовом периоде ещё не было вовсе, неотличимо от видео с
        нулём просмотров — оба попадают в список."""
        prev_idx, last_idx = self._get_period_indices()
        if prev_idx is None or last_idx is None or out_full is None or not len(out_full):
            return None, None
        col_prev = self.metric_cols[prev_idx]
        col_last = self.metric_cols[last_idx]
        if col_prev not in out_full.columns or col_last not in out_full.columns:
            return None, None

        mask = self._awake_row_mask(out_full, col_prev, col_last)
        if not mask.any():
            return None, None

        drop_cols = [c for c in ("ID рубрики", "ID подрубрики", "Пример подрубрики") if c in out_full.columns]
        vid = out_full[mask].drop(columns=drop_cols)
        last_num = pd.to_numeric(vid[col_last], errors="coerce").fillna(0)
        vid = vid.assign(_k=last_num).sort_values("_k", ascending=False, kind="stable").drop(columns="_k")
        vid = vid.reset_index(drop=True)

        rub_c, sub_c = "Основная рубрика", "Подрубрика"
        if rub_c not in out_full.columns or sub_c not in out_full.columns:
            return vid, None
        tmp = pd.DataFrame({
            rub_c: out_full[rub_c].to_numpy(),
            sub_c: out_full[sub_c].to_numpy(),
            "_prev": pd.to_numeric(out_full[col_prev], errors="coerce").fillna(0).to_numpy(),
            "_last": pd.to_numeric(out_full[col_last], errors="coerce").fillna(0).to_numpy(),
            "_awake": mask.to_numpy(),
        })
        tmp["_awake_last"] = tmp["_last"].where(tmp["_awake"], 0.0)
        g = tmp.groupby([rub_c, sub_c], sort=False).agg(
            total=("_awake", "size"), awake=("_awake", "sum"),
            prev=("_prev", "sum"), last=("_last", "sum"),
            awake_last=("_awake_last", "sum")).reset_index()
        g = g[g["awake"] > 0]
        if g.empty:
            return vid, None
        themes = pd.DataFrame({
            rub_c: g[rub_c].to_numpy(),
            sub_c: g[sub_c].to_numpy(),
            "Видео в подрубрике": g["total"].astype(int).to_numpy(),
            "Выросли с нуля, шт": g["awake"].astype(int).to_numpy(),
            "Доля подрубрики, %": (g["awake"] / g["total"] * 100).round(1).to_numpy(),
            f"{col_prev} (вся подрубрика)": g["prev"].to_numpy(),
            f"{col_last} (вся подрубрика)": g["last"].to_numpy(),
            f"{col_last} (только выросшие с нуля)": g["awake_last"].to_numpy(),
            "Вся подрубрика с нуля": ["Да" if self._is_awake_from_zero([pv, lv], 0, 1) else "Нет"
                                       for pv, lv in zip(g["prev"], g["last"])],
        })
        themes = themes.sort_values(f"{col_last} (только выросшие с нуля)",
                                    ascending=False, kind="stable").reset_index(drop=True)
        return vid, themes

    def expand_all_tree(self):
        """Разворачивает все узлы дерева рубрик."""
        for item in self.res_tree.get_children(""):
            self.res_tree.item(item, open=True)

    def collapse_all_tree(self):
        """Сворачивает все узлы дерева рубрик."""
        for item in self.res_tree.get_children(""):
            self.res_tree.item(item, open=False)

    def set_trend_filter(self, mode):
        """Переключает фильтр дерева: 'all' (все), 'fallen' (упавшие), 'grown' (выросшие),
        'zero' (нулевые — трафика нет вообще), 'flat' (без изменений — трафик есть, но динамика 0),
        'awake' (с нуля — в базовом периоде 0, в целевом > 0; подмножество «выросших», НЕ пятый
        сегмент разбиения: в сумму четырёх остальных не входит).

        ВАЖНО про полноту набора: 'grown' + 'fallen' + 'zero' + 'flat' вместе покрывают ВСЕ
        подрубрики без пересечений, поэтому сумма ИТОГО по четырём фильтрам обязана совпадать
        с ИТОГО по фильтру «Все». До появления 'flat' три фильтра были заданы несогласованно
        ('zero' — это «все метрики нулевые», а не «динамика 0»), и подрубрики с ненулевым, но
        неизменившимся трафиком не проходили ни один фильтр и молча выпадали из всех подсчётов."""
        prev_idx, last_idx = self._get_period_indices()
        if mode in ("grown", "fallen", "flat", "awake") and (prev_idx is None or last_idx is None):
            messagebox.showinfo(
                "Анализ динамики",
                "Для анализа динамики (выросшие / упавшие / без изменений / с нуля) файл должен содержать "
                "минимум 2 периода (например, visits_june и visits_july)."
            )
            self.trend_mode = "all"
            self._update_trend_buttons_ui()
            return
        if mode == "zero" and not getattr(self, "metric_cols", None):
            messagebox.showinfo(
                "Анализ нулевых тем",
                "В загруженном файле нет числовых колонок просмотров."
            )
            self.trend_mode = "all"
            self._update_trend_buttons_ui()
            return

        self.trend_mode = mode
        self._update_trend_buttons_ui()
        if mode == "awake":
            # первый расчёт среза на ~2 млн видео — несколько секунд; дальше из кэша
            try:
                self.set_status_text("⏳ Ищу видео, выросшие с нуля...")
                self.update_idletasks()
            except Exception:
                pass
        self.populate_tree()

        # Сбрасываем выбранный узел справа
        self.current_rub = None
        self.current_sub = None
        self._render_queries([])
        self.lbl_right_title.configure(text="Запросы подрубрики (выберите категорию слева):")

    def _update_trend_buttons_ui(self):
        """Обновляет подсветку кнопок трендов (Все / Упавшие / Выросшие / Нулевые / Без изменений)."""
        self.btn_trend_all.configure(fg_color="#2a2a2a", text_color="#cccccc")
        self.btn_trend_fallen.configure(fg_color="#2a2a2a", text_color="#ff8888")
        self.btn_trend_grown.configure(fg_color="#2a2a2a", text_color="#88ff88")
        if hasattr(self, "btn_trend_zero"):
            self.btn_trend_zero.configure(fg_color="#2a2a2a", text_color="#dddddd")
        if hasattr(self, "btn_trend_flat"):
            self.btn_trend_flat.configure(fg_color="#2a2a2a", text_color="#bbbbdd")
        if hasattr(self, "btn_trend_awake"):
            self.btn_trend_awake.configure(fg_color="#2a2a2a", text_color="#88dddd")

        if self.trend_mode == "all":
            self.btn_trend_all.configure(fg_color="#1f538d", text_color="#ffffff")
        elif self.trend_mode == "fallen":
            self.btn_trend_fallen.configure(fg_color="#b22222", text_color="#ffffff")
        elif self.trend_mode == "grown":
            self.btn_trend_grown.configure(fg_color="#1e7e34", text_color="#ffffff")
        elif self.trend_mode == "zero" and hasattr(self, "btn_trend_zero"):
            self.btn_trend_zero.configure(fg_color="#555555", text_color="#ffffff")
        elif self.trend_mode == "flat" and hasattr(self, "btn_trend_flat"):
            self.btn_trend_flat.configure(fg_color="#4a4a66", text_color="#ffffff")
        elif self.trend_mode == "awake" and hasattr(self, "btn_trend_awake"):
            self.btn_trend_awake.configure(fg_color="#1f7a7a", text_color="#ffffff")

    def _trend_mode_desc(self):
        """Человеческая подпись активного фильтра для статуса и заголовков листов.

        Одна точка на оба экспорта (XLSX и CSV): раньше эта же цепочка if-else
        была скопирована в export_xlsx и export_csv, и при добавлении нового
        режима её пришлось бы править в двух местах — забыли бы в одном, и в
        отчёте молча стояла бы пустая подпись вместо названия фильтра."""
        return {
            "grown":  " (Выросшие)",
            "fallen": " (Упавшие)",
            "zero":   " (Нулевые)",
            "flat":   " (Без изменений)",
            "awake":  " (С нуля)",
        }.get(self.trend_mode, "")

    def _get_active_filtered_struct(self, source=None):
        """Возвращает структуру (OrderedDict рубрик и подрубрик) с учетом текущего фильтра self.trend_mode.

        source — необязательный снимок структуры. Экспорт передаёт сюда копию,
        снятую в главном потоке, чтобы правки дерева во время выгрузки не роняли
        перебор и не давали отчёт наполовину из старой, наполовину из новой структуры."""
        base = self.struct if source is None else source
        prev_idx, last_idx = self._get_period_indices()
        has_dyn = (prev_idx is not None and last_idx is not None)

        if self.trend_mode == "all":
            return base
        if self.trend_mode in ("grown", "fallen", "flat", "awake") and not has_dyn:
            # Как и в populate_tree: без двух периодов фильтровать нечем.
            # Раньше здесь не срабатывал ни один elif и возвращался ПУСТОЙ словарь —
            # экспорт отвечал «Нет данных», хотя на экране были все рубрики.
            return base
        if self.trend_mode == "zero" and not getattr(self, "metric_cols", None):
            return base

        active = OrderedDict()
        awake_alloc = (self._awake_alloc(None if source is None else base)
                       if self.trend_mode == "awake" else {})
        for rub, subs in base.items():
            if self.trend_mode == "awake":
                sub_sums = {}
            else:
                sub_sums = {sub: self._metric_sums_cached(rub, sub, qs) for sub, qs in subs.items()}

            if self.trend_mode == "grown" and has_dyn:
                grown_subs = OrderedDict()
                for sub, qs in subs.items():
                    s_dyn_num, _, _ = self._calc_dynamics(sub_sums[sub][prev_idx], sub_sums[sub][last_idx])
                    if s_dyn_num > 0:
                        grown_subs[sub] = qs
                if grown_subs:
                    active[rub] = grown_subs
            elif self.trend_mode == "fallen" and has_dyn:
                fallen_subs = OrderedDict()
                for sub, qs in subs.items():
                    s_dyn_num, _, _ = self._calc_dynamics(sub_sums[sub][prev_idx], sub_sums[sub][last_idx])
                    if s_dyn_num < 0:
                        fallen_subs[sub] = qs
                if fallen_subs:
                    active[rub] = fallen_subs
            elif self.trend_mode == "zero":
                zero_subs = OrderedDict()
                for sub, qs in subs.items():
                    if all(v == 0 for v in sub_sums[sub]):
                        zero_subs[sub] = qs
                if zero_subs:
                    active[rub] = zero_subs
            elif self.trend_mode == "flat" and has_dyn:
                # Трафик ЕСТЬ (иначе это «Нулевые»), но между выбранными периодами
                # он не изменился. Именно эти подрубрики раньше не проходили ни один
                # фильтр: в «выросшие» не берёт условие > 0, в «упавшие» — < 0, а в
                # «нулевые» — требование «все метрики по нулю». Проверка на all(...)
                # обязана быть ровно той же, что в ветке "zero", иначе сегменты
                # начнут пересекаться и сумма снова разойдётся с общим числом.
                flat_subs = OrderedDict()
                for sub, qs in subs.items():
                    s_dyn_num, _, _ = self._calc_dynamics(sub_sums[sub][prev_idx], sub_sums[sub][last_idx])
                    if s_dyn_num == 0 and not all(v == 0 for v in sub_sums[sub]):
                        flat_subs[sub] = qs
                if flat_subs:
                    active[rub] = flat_subs
            elif self.trend_mode == "awake" and has_dyn:
                # «С нуля» по отдельным видео (v1.18.2): в подрубрике остаются
                # только названия видео, у которых база 0, а цель > 0.
                awake_subs = OrderedDict()
                for sub, qs in subs.items():
                    aw = awake_alloc.get((rub, sub), ([], None))[0]
                    if aw:
                        awake_subs[sub] = aw
                if awake_subs:
                    active[rub] = awake_subs
        return active

    def sort_res_tree(self, col):
        """Сортирует дерево рубрик и подрубрик по клику на заголовок столбца."""
        if getattr(self, "tree_sort_col", None) == col:
            self.tree_sort_reverse = not self.tree_sort_reverse
        else:
            self.tree_sort_col = col
            # По умолчанию для текста — по возрастанию (А-Я), для чисел и динамики — по убыванию (макс-мин)
            self.tree_sort_reverse = (col != "#0")

        self._apply_tree_columns()
        self.populate_tree()

    def sort_query_tree(self, col):
        """Сортирует правый список запросов по клику на заголовок столбца."""
        if getattr(self, "query_sort_col", None) == col:
            self.query_sort_reverse = not self.query_sort_reverse
        else:
            self.query_sort_col = col
            # Для текста и интента по умолчанию А-Я, для числовых колонок просмотров и
            # динамики — по убыванию (сначала больше/сильнее выросшие), как и в дереве слева
            # col == "query" тоже начинается с "q", но это текстовая колонка —
            # иначе первый клик по «Текст запроса» сортировал Я-А
            # «delta» — тоже числовая: первый клик должен давать САМЫЙ выросший сверху
            self.query_sort_reverse = ((col.startswith("q") and col != "query")
                                       or col in ("dyn", "delta"))

        self._apply_tree_columns()
        self._render_queries(getattr(self, "_current_raw_queries", []))

    def _apply_tree_columns(self):
        """Добавляет в дерево колонки трафика и динамики, настраивает заголовки и клики для сортировки.

        ВАЖНО: ширины колонок выставляются ТОЛЬКО когда меняется сам набор колонок.
        Раньше каждый вызов (в том числе на клик по заголовку для сортировки) заново
        задавал ширины — а ширина ttk.Treeview складывается из ширин её колонок.
        Из-за этого при сортировке заново «раздувался» запрос ширины, левая панель
        забирала себе всё место, и правая сплющивалась в полоску. Заодно теперь не
        сбрасывается ширина, которую пользователь подтянул мышью.
        """
        if "res_tree" not in self.__dict__ or "query_tree" not in self.__dict__:
            return

        prev_idx, last_idx = self._get_period_indices()
        has_dyn = (prev_idx is not None and last_idx is not None)

        cols = ["cnt"] + [f"m{i}" for i in range(len(self.metric_cols))]
        if has_dyn:
            cols.append("dyn")
            cols.append("delta")        # абсолютный прирост: цель минус база

        # Подпись набора колонок: меняется — перестраиваем, совпала — только заголовки
        signature = (tuple(self.metric_cols), has_dyn, bool(self.query_url), self.show_mau)
        rebuild = signature != getattr(self, "_tree_cols_signature", None)
        self._tree_cols_signature = signature

        if rebuild:
            self.res_tree.configure(columns=tuple(cols))

        def _arrow(col, current_col, reverse):
            if col == current_col:
                return " ▼" if reverse else " ▲"
            return ""

        # Левое дерево
        t_col = getattr(self, "tree_sort_col", None)
        t_rev = getattr(self, "tree_sort_reverse", False)

        self.res_tree.heading(
            "#0",
            text=f"Название рубрики / подрубрики{_arrow('#0', t_col, t_rev)}",
            command=lambda: self.sort_res_tree("#0")
        )
        if rebuild:
            self.res_tree.column("#0", width=310, minwidth=200, anchor="w")

        self.res_tree.heading(
            "cnt",
            text=f"Запросов{_arrow('cnt', t_col, t_rev)}",
            command=lambda: self.sort_res_tree("cnt")
        )
        if rebuild:
            self.res_tree.column("cnt", width=80, minwidth=60, anchor="e")

        for i, name in enumerate(self.metric_cols):
            c_key = f"m{i}"
            self.res_tree.heading(
                c_key,
                text=f"{name}{self._metric_suffix()}{_arrow(c_key, t_col, t_rev)}",
                command=lambda c=c_key: self.sort_res_tree(c)
            )
            if rebuild:
                self.res_tree.column(c_key, width=85, minwidth=60, anchor="e")

        if has_dyn:
            last_name = self.metric_cols[last_idx]
            prev_name = self.metric_cols[prev_idx]
            dyn_base_title = f"Δ% ({last_name} к {prev_name})"
            self.res_tree.heading(
                "dyn",
                text=f"{dyn_base_title}{_arrow('dyn', t_col, t_rev)}",
                command=lambda: self.sort_res_tree("dyn")
            )
            if rebuild:
                self.res_tree.column("dyn", width=140, minwidth=60, anchor="center")

            self.res_tree.heading(
                "delta",
                text=f"Прирост ({last_name} - {prev_name}){self._metric_suffix()}"
                     f"{_arrow('delta', t_col, t_rev)}",
                command=lambda: self.sort_res_tree("delta")
            )
            if rebuild:
                self.res_tree.column("delta", width=150, minwidth=70, anchor="e")

        # Правый список запросов
        q_col = getattr(self, "query_sort_col", None)
        q_rev = getattr(self, "query_sort_reverse", False)

        qcols = ["intent"] + ([f"q{i}" for i in range(len(self.metric_cols))] if self.metric_cols else [])
        if has_dyn:
            qcols.append("dyn")
            qcols.append("delta")       # абсолютный прирост по запросу, как в дереве слева
        if self.query_url:
            qcols.append("url")
        if rebuild:
            self.query_tree.configure(columns=tuple(["query"] + qcols))

        self.query_tree.heading(
            "query",
            text=f"Текст поискового запроса{_arrow('query', q_col, q_rev)}",
            command=lambda: self.sort_query_tree("query")
        )
        if rebuild:
            # Ширины правого списка чуть поджаты (было 300/85/140), чтобы новая
            # колонка «Прирост» помещалась в панель без горизонтальной прокрутки.
            # Любую колонку по-прежнему можно растянуть мышью.
            self.query_tree.column("query", width=275, minwidth=200, anchor="w")

        self.query_tree.heading(
            "intent",
            text=f"Видео-Интент{_arrow('intent', q_col, q_rev)}",
            command=lambda: self.sort_query_tree("intent")
        )
        if rebuild:
            self.query_tree.column("intent", width=110, minwidth=60, anchor="center")

        for i, name in enumerate(self.metric_cols):
            c_key = f"q{i}"
            self.query_tree.heading(
                c_key,
                text=f"{name}{self._metric_suffix()}{_arrow(c_key, q_col, q_rev)}",
                command=lambda c=c_key: self.sort_query_tree(c)
            )
            if rebuild:
                self.query_tree.column(c_key, width=80, minwidth=60, anchor="e")

        if has_dyn:
            q_last_name = self.metric_cols[last_idx]
            q_prev_name = self.metric_cols[prev_idx]
            self.query_tree.heading(
                "dyn",
                text=f"Δ% ({q_last_name} к {q_prev_name}){_arrow('dyn', q_col, q_rev)}",
                command=lambda: self.sort_query_tree("dyn")
            )
            if rebuild:
                self.query_tree.column("dyn", width=125, minwidth=60, anchor="center")

            # Сортировка по Δ% поднимает наверх запросы «1 визит было — 353 стало»
            # (+35 200%), то есть шум. Абсолютный прирост показывает, кто реально
            # принёс трафик. В дереве слева такая колонка есть, здесь её не было.
            self.query_tree.heading(
                "delta",
                text=f"Прирост ({q_last_name} - {q_prev_name}){self._metric_suffix()}"
                     f"{_arrow('delta', q_col, q_rev)}",
                command=lambda: self.sort_query_tree("delta")
            )
            if rebuild:
                self.query_tree.column("delta", width=150, minwidth=70, anchor="e")

        if self.query_url:
            self.query_tree.heading(
                "url",
                text=f"Ссылка{_arrow('url', q_col, q_rev)}",
                command=lambda: self.sort_query_tree("url")
            )
            if rebuild:
                self.query_tree.column("url", width=220, minwidth=60, anchor="w")

        # Строка ИТОГО повторяет набор и ширины колонок дерева
        self._sync_total_columns()

    def toggle_mau_view(self):
        """Переключает показ просмотров / оценки MAU в дереве."""
        self.show_mau = bool(self.cb_show_mau.get())
        try:
            self._read_report_settings()    # подхватываем коэффициент из настроек
        except Exception:
            pass
        try:
            self._apply_tree_columns()
            self.populate_tree()
            self._refresh_right_panel()
        except Exception as e:
            # Раньше здесь был голый `except: pass`, и до первой кластеризации
            # галочка просто ничего не делала — молча.
            self.set_status_text(f"Показ MAU: {e}")

    def _on_mau_coef_changed(self, event=None):
        """Коэффициент правится в настройках, а дерево уже нарисовано по старому.
        Пересчитываем сразу, чтобы экран и выгрузка не разъезжались."""
        try:
            old = float(self.mau_coef or G.MAU_COEF)
        except Exception:
            old = G.MAU_COEF
        try:
            new, _ = self._read_report_settings()
        except Exception:
            return
        if self.show_mau and abs(new - old) > 1e-12:
            try:
                self.populate_tree()
                self._refresh_right_panel()
            except Exception:
                pass

    def _mau(self, value):
        """Пересчёт просмотров в оценку MAU, если включён показ MAU."""
        if not self.show_mau:
            return value
        try:
            return value * float(self.mau_coef or G.MAU_COEF)
        except Exception:
            return value

    def _metric_suffix(self):
        return " (MAU)" if self.show_mau else ""

    def _sync_total_columns(self):
        """Подгоняет колонки строки ИТОГО под колонки дерева.

        Ширину берём не из своих констант, а прямо у res_tree — тогда строка
        остаётся выровненной и после того, как пользователь потянул границу
        колонки мышью."""
        if "total_tree" not in self.__dict__ or "res_tree" not in self.__dict__:
            return
        try:
            cols = self.res_tree.cget("columns")
            if isinstance(cols, str):
                cols = self.res_tree.tk.splitlist(cols)
            cols = tuple(cols)
            if tuple(self.total_tree.cget("columns") or ()) != cols:
                self.total_tree.configure(columns=cols)
            for c in ("#0",) + cols:
                self.total_tree.column(
                    c,
                    width=self.res_tree.column(c, "width"),
                    minwidth=self.res_tree.column(c, "minwidth"),
                    anchor=self.res_tree.column(c, "anchor"),
                    stretch=self.res_tree.column(c, "stretch"),
                )
        except Exception:
            pass

    def _render_total_row(self, filtered_rubs, has_dyn, prev_idx, last_idx, fmt):
        """Заполняет строку ИТОГО суммами по тому, что сейчас показано в дереве.

        ВАЖНО про общий процент: он считается как (Σцель − Σбаза) / Σбаза, а НЕ как
        среднее из процентов рубрик. Среднее перекосила бы любая мелкая рубрика с
        трёхзначным ростом, и в отчёт ушла бы неверная цифра.

        ВАЖНО про фильтр: суммируется именно показанное. Поэтому подпись строки
        всегда говорит, по чему считали, — иначе отфильтрованную сумму легко
        принять за общую."""
        if "total_tree" not in self.__dict__:
            return
        for item in self.total_tree.get_children():
            self.total_tree.delete(item)
        if not filtered_rubs:
            self.total_sums = []
            self.total_dyn_str = ""
            return

        n_metrics = len(self.metric_cols)
        totals = [0] * n_metrics
        for rd in filtered_rubs:
            for i in range(n_metrics):
                if i < len(rd["sums"]):
                    totals[i] += rd["sums"][i]
        total_count = sum(rd["count"] for rd in filtered_rubs)

        caption = {
            "grown": "📈 ИТОГО (только выросшие)",
            "fallen": "📉 ИТОГО (только упавшие)",
            "zero":  "⚪ ИТОГО (только нулевые)",
            "flat":  "➖ ИТОГО (только без изменений)",
            "awake": "🆕 ИТОГО (только видео, выросшие с нуля)",
        }.get(self.trend_mode, "ИТОГО по всем рубрикам")

        # число запросов коэффициентом не пересчитывается — MAU только для трафика
        row = [fmt(total_count)] + [fmt(self._mau(v)) for v in totals]
        tag = "total_row"
        dyn_str = ""
        if has_dyn and n_metrics > max(prev_idx, last_idx):
            dyn_num, dyn_str, dyn_tag = self._calc_dynamics(totals[prev_idx], totals[last_idx])
            row.append(dyn_str)
            delta = self._mau(totals[last_idx] - totals[prev_idx])
            dv = int(round(delta))
            row.append(f"+{dv:,}".replace(",", " ") if dv > 0 else f"{dv:,}".replace(",", " "))
            tag = "total_pos" if dyn_num > 0 else ("total_neg" if dyn_num < 0 else "total_row")

        self.total_tree.insert("", "end", text=caption, values=tuple(row), tags=(tag,))
        self._sync_total_columns()
        # запоминаем для нижней подписи
        self.total_sums = totals
        self.total_count = total_count
        self.total_dyn_str = dyn_str

    def populate_tree(self):
        if "res_tree" not in self.__dict__:
            return
        for item in self.res_tree.get_children():
            self.res_tree.delete(item)

        if not self.struct:
            self.lbl_results_summary.configure(text="Результаты не сформированы.")
            if "total_tree" in self.__dict__:
                for item in self.total_tree.get_children():
                    self.total_tree.delete(item)
            self.total_sums = []
            self.total_dyn_str = ""
            return

        def fmt(n):
            return f"{int(round(n)):,}".replace(",", " ")

        def fmt_signed(n):
            """Прирост со знаком: минус у просевшей темы должен быть заметен."""
            v = int(round(n))
            return f"+{v:,}".replace(",", " ") if v > 0 else f"{v:,}".replace(",", " ")

        prev_idx, last_idx = self._get_period_indices()
        has_dyn = (prev_idx is not None and last_idx is not None)

        # 1. Рассчитываем метрики и динамику для всех рубрик и подрубрик
        rub_data = []
        total_grown_rubs = 0
        total_fallen_rubs = 0

        for rub, subs in self.struct.items():
            rub_count = sum(len(qs) for qs in subs.values())
            sub_sums = {sub: self._metric_sums_cached(rub, sub, qs) for sub, qs in subs.items()}
            rub_sums = [0] * len(self.metric_cols)
            for vals in sub_sums.values():
                for i, v in enumerate(vals):
                    rub_sums[i] += v

            if has_dyn:
                r_dyn_num, r_dyn_str, r_tag = self._calc_dynamics(rub_sums[prev_idx], rub_sums[last_idx])
            else:
                r_dyn_num, r_dyn_str, r_tag = 0.0, "-", "dyn_zero"

            if r_dyn_num > 0:
                total_grown_rubs += 1
            elif r_dyn_num < 0:
                total_fallen_rubs += 1

            sub_items = []
            for sub, qs in subs.items():
                s_sums = sub_sums[sub]
                if has_dyn:
                    s_dyn_num, s_dyn_str, s_tag = self._calc_dynamics(s_sums[prev_idx], s_sums[last_idx])
                else:
                    s_dyn_num, s_dyn_str, s_tag = 0.0, "-", "dyn_zero"
                sub_items.append({
                    "sub": sub,
                    "count": len(qs),
                    "sums": s_sums,
                    "dyn_num": s_dyn_num,
                    "dyn_str": s_dyn_str,
                    "tag": s_tag
                })

            rub_data.append({
                "rub": rub,
                "count": rub_count,
                "sums": rub_sums,
                "dyn_num": r_dyn_num,
                "dyn_str": r_dyn_str,
                "tag": r_tag,
                "sub_items": sub_items
            })

        # 2. Фильтрация
        if self.trend_mode == "grown" and has_dyn:
            filtered_rubs = []
            for rd in rub_data:
                grown_subs = [s for s in rd["sub_items"] if s["dyn_num"] > 0]
                if grown_subs:
                    f_count = sum(s["count"] for s in grown_subs)
                    f_sums = [sum(s["sums"][i] for s in grown_subs) for i in range(len(self.metric_cols))]
                    f_dyn_num, f_dyn_str, f_tag = self._calc_dynamics(f_sums[prev_idx], f_sums[last_idx])
                    rd_copy = dict(rd)
                    rd_copy["count"] = f_count
                    rd_copy["sums"] = f_sums
                    rd_copy["dyn_num"] = f_dyn_num
                    rd_copy["dyn_str"] = f_dyn_str
                    rd_copy["tag"] = f_tag
                    rd_copy["sub_items"] = grown_subs
                    filtered_rubs.append(rd_copy)
        elif self.trend_mode == "fallen" and has_dyn:
            filtered_rubs = []
            for rd in rub_data:
                fallen_subs = [s for s in rd["sub_items"] if s["dyn_num"] < 0]
                if fallen_subs:
                    f_count = sum(s["count"] for s in fallen_subs)
                    f_sums = [sum(s["sums"][i] for s in fallen_subs) for i in range(len(self.metric_cols))]
                    f_dyn_num, f_dyn_str, f_tag = self._calc_dynamics(f_sums[prev_idx], f_sums[last_idx])
                    rd_copy = dict(rd)
                    rd_copy["count"] = f_count
                    rd_copy["sums"] = f_sums
                    rd_copy["dyn_num"] = f_dyn_num
                    rd_copy["dyn_str"] = f_dyn_str
                    rd_copy["tag"] = f_tag
                    rd_copy["sub_items"] = fallen_subs
                    filtered_rubs.append(rd_copy)
        elif self.trend_mode == "zero":
            filtered_rubs = []
            for rd in rub_data:
                zero_subs = [s for s in rd["sub_items"] if all(v == 0 for v in s["sums"])]
                if zero_subs:
                    f_count = sum(s["count"] for s in zero_subs)
                    f_sums = [sum(s["sums"][i] for s in zero_subs) for i in range(len(self.metric_cols))]
                    rd_copy = dict(rd)
                    rd_copy["count"] = f_count
                    rd_copy["sums"] = f_sums
                    rd_copy["dyn_num"] = 0.0
                    rd_copy["dyn_str"] = "0.0%" if has_dyn else "-"
                    rd_copy["tag"] = "dyn_zero"
                    rd_copy["sub_items"] = zero_subs
                    filtered_rubs.append(rd_copy)
        elif self.trend_mode == "flat" and has_dyn:
            # Зеркало ветки "flat" в _get_active_filtered_struct: динамика ровно 0,
            # но трафик ненулевой. Условия должны совпадать один в один, иначе
            # дерево на экране и выгрузка разойдутся между собой.
            filtered_rubs = []
            for rd in rub_data:
                flat_subs = [s for s in rd["sub_items"]
                             if s["dyn_num"] == 0 and not all(v == 0 for v in s["sums"])]
                if flat_subs:
                    f_count = sum(s["count"] for s in flat_subs)
                    f_sums = [sum(s["sums"][i] for s in flat_subs) for i in range(len(self.metric_cols))]
                    f_dyn_num, f_dyn_str, f_tag = self._calc_dynamics(f_sums[prev_idx], f_sums[last_idx])
                    rd_copy = dict(rd)
                    rd_copy["count"] = f_count
                    rd_copy["sums"] = f_sums
                    rd_copy["dyn_num"] = f_dyn_num
                    rd_copy["dyn_str"] = f_dyn_str
                    rd_copy["tag"] = f_tag
                    rd_copy["sub_items"] = flat_subs
                    filtered_rubs.append(rd_copy)
        elif self.trend_mode == "awake" and has_dyn:
            # По отдельным видео (v1.18.2): у каждой подрубрики число и трафик
            # только видео, выросших с нуля (_awake_alloc); подрубрики без
            # таких видео скрыты. Тот же расчёт, что в _get_active_filtered_struct.
            filtered_rubs = []
            for rd in rub_data:
                awake_subs = []
                for s_it in rd["sub_items"]:
                    qs_full = self.struct.get(rd["rub"], {}).get(s_it["sub"], [])
                    aw_list, aw_sums = self._awake_view(qs_full, rd["rub"], s_it["sub"])
                    if not aw_list:
                        continue
                    a_dyn, a_str, a_tag = self._calc_dynamics(aw_sums[prev_idx], aw_sums[last_idx])
                    awake_subs.append({"sub": s_it["sub"], "count": len(aw_list), "sums": aw_sums,
                                       "dyn_num": a_dyn, "dyn_str": a_str, "tag": a_tag})
                if awake_subs:
                    f_count = sum(s["count"] for s in awake_subs)
                    f_sums = [sum(s["sums"][i] for s in awake_subs) for i in range(len(self.metric_cols))]
                    f_dyn_num, f_dyn_str, f_tag = self._calc_dynamics(f_sums[prev_idx], f_sums[last_idx])
                    rd_copy = dict(rd)
                    rd_copy["count"] = f_count
                    rd_copy["sums"] = f_sums
                    rd_copy["dyn_num"] = f_dyn_num
                    rd_copy["dyn_str"] = f_dyn_str
                    rd_copy["tag"] = f_tag
                    rd_copy["sub_items"] = awake_subs
                    filtered_rubs.append(rd_copy)
        else:
            filtered_rubs = rub_data

        # 3. Сортировка рубрик и подрубрик по активному столбцу дерева
        sort_col = getattr(self, "tree_sort_col", "cnt")
        sort_rev = getattr(self, "tree_sort_reverse", True)

        def _get_rub_key(rd):
            if sort_col == "#0":
                return str(rd["rub"]).lower()
            elif sort_col == "cnt":
                return rd["count"]
            elif sort_col.startswith("m"):
                try:
                    idx = int(sort_col[1:])
                    return rd["sums"][idx] if idx < len(rd["sums"]) else 0
                except Exception:
                    return 0
            elif sort_col == "dyn":
                return rd["dyn_num"]
            elif sort_col == "delta":
                try:
                    return rd["sums"][last_idx] - rd["sums"][prev_idx]
                except Exception:
                    return 0
            return rd["count"]

        def _get_sub_key(s):
            if sort_col == "#0":
                return str(s["sub"]).lower()
            elif sort_col == "cnt":
                return s["count"]
            elif sort_col.startswith("m"):
                try:
                    idx = int(sort_col[1:])
                    return s["sums"][idx] if idx < len(s["sums"]) else 0
                except Exception:
                    return 0
            elif sort_col == "dyn":
                return s["dyn_num"]
            elif sort_col == "delta":
                try:
                    return s["sums"][last_idx] - s["sums"][prev_idx]
                except Exception:
                    return 0
            return s["count"]

        for rd in filtered_rubs:
            rd["sub_items"].sort(key=_get_sub_key, reverse=sort_rev)

        filtered_rubs.sort(key=_get_rub_key, reverse=sort_rev)

        # 3. Заполнение дерева
        total_shown_rubs = len(filtered_rubs)
        total_shown_subs = 0
        total_shown_qs = 0

        for rd in filtered_rubs:
            row_vals = [fmt(rd["count"])] + [fmt(self._mau(v)) for v in rd["sums"]]
            if has_dyn:
                row_vals.append(rd["dyn_str"])
                row_vals.append(fmt_signed(self._mau(rd["sums"][last_idx] - rd["sums"][prev_idx])))

            rub_node = self.res_tree.insert(
                "", "end",
                text=rd["rub"],
                values=tuple(row_vals),
                open=True,
                tags=(rd["tag"],)
            )

            for s in rd["sub_items"]:
                total_shown_subs += 1
                total_shown_qs += s["count"]
                s_row = [fmt(s["count"])] + [fmt(self._mau(v)) for v in s["sums"]]
                if has_dyn:
                    s_row.append(s["dyn_str"])
                    s_row.append(fmt_signed(self._mau(s["sums"][last_idx] - s["sums"][prev_idx])))

                self.res_tree.insert(
                    rub_node, "end",
                    text=s["sub"],
                    values=tuple(s_row),
                    tags=(s["tag"],)
                )

        # 4. Строка ИТОГО под деревом (по тому, что реально показано)
        self._render_total_row(filtered_rubs, has_dyn, prev_idx, last_idx, fmt)

        # 5. Сводка
        if self.trend_mode == "grown":
            summary = (
                f"📈 ВЫРОСШИЕ ТЕМЫ: {total_shown_rubs} рубрик | "
                f"{total_shown_subs} подрубрик | {total_shown_qs:,} запросов"
            ).replace(",", " ")
        elif self.trend_mode == "fallen":
            summary = (
                f"📉 УПАВШИЕ ТЕМЫ: {total_shown_rubs} рубрик | "
                f"{total_shown_subs} подрубрик | {total_shown_qs:,} запросов"
            ).replace(",", " ")
        elif self.trend_mode == "zero":
            summary = (
                f"⚪ НУЛЕВЫЕ ТЕМЫ (0 просмотров): {total_shown_rubs} рубрик | "
                f"{total_shown_subs} подрубрик | {total_shown_qs:,} запросов"
            ).replace(",", " ")
        elif self.trend_mode == "flat":
            summary = (
                f"➖ ТЕМЫ БЕЗ ИЗМЕНЕНИЙ (трафик есть, динамика 0.0%): {total_shown_rubs} рубрик | "
                f"{total_shown_subs} подрубрик | {total_shown_qs:,} запросов"
            ).replace(",", " ")
        elif self.trend_mode == "awake":
            summary = (
                f"🆕 ВИДЕО С НУЛЯ (было 0 → стало > 0): {total_shown_qs:,} видео | "
                f"{total_shown_subs} подрубрик | {total_shown_rubs} рубрик"
            ).replace(",", " ")
        else:
            trend_info = f" (Выросших рубрик: {total_grown_rubs}, Упавших: {total_fallen_rubs})" if has_dyn else ""
            summary = (
                f"Всего рубрик: {len(self.struct)} | Подрубрик: {sum(len(s) for s in self.struct.values())} | "
                f"Уникальных запросов: {sum(len(q) for s in self.struct.values() for q in s.values()):,}{trend_info}"
            ).replace(",", " ")

        # Дублируем суммы в подпись: её видно всегда, даже если строку ИТОГО
        # отлистали по горизонтали
        tot_sums = getattr(self, "total_sums", None)
        if tot_sums and self.metric_cols:
            parts = " | ".join(f"{name}{self._metric_suffix()}: {fmt(self._mau(v))}"
                               for name, v in zip(self.metric_cols, tot_sums))
            dyn_part = getattr(self, "total_dyn_str", "")
            summary += f"\nΣ ТРАФИК ({'показанное' if self.trend_mode != 'all' else 'всё'}): {parts}"
            if dyn_part:
                summary += f"   |   Δ% общая: {dyn_part}"

        self.lbl_results_summary.configure(text=summary)

    def on_tree_select(self, event=None):
        selected = self.res_tree.selection()
        if not selected:
            return
        node = selected[0]
        parent = self.res_tree.parent(node)
        if parent:
            rub = self.res_tree.item(parent, "text")
            sub = self.res_tree.item(node, "text")
        else:
            rub = self.res_tree.item(node, "text")
            sub = None
        # Выбрали другой узел — сбрасываем быстрый поиск. Раньше поле оставалось
        # заполненным, а список показывался НЕотфильтрованным: выглядело так,
        # будто фильтр применён, хотя это не так.
        try:
            if self.entry_filter.get():
                self.entry_filter.delete(0, "end")
        except Exception:
            pass
        self._show_queries_for(rub, sub)

    def _show_queries_for(self, rub, sub, apply_filter=False):
        """Заполняет правую панель для рубрики/подрубрики и запоминает выбор."""
        self.current_rub = rub
        self.current_sub = sub
        if not rub:
            self.lbl_right_title.configure(text="Запросы подрубрики (выберите категорию слева):")
            self._render_queries([])
            return
        if sub is not None:
            queries = self._awake_filter_queries(rub, sub, self.struct.get(rub, {}).get(sub, []))
            extra = ""
            if getattr(self, "metric_cols", None):
                sums = (self._awake_view(None, rub, sub)[1]
                        if self.trend_mode == "awake" else self._metric_sums(queries))
                extra = "  |  " + ", ".join(
                    f"{name}{self._metric_suffix()}: {int(round(self._mau(v))):,}".replace(",", " ")
                    for name, v in zip(self.metric_cols, sums))
            cnt = f"{len(queries):,}".replace(",", " ")
            self.lbl_right_title.configure(
                text=f"Запросы: «{sub}» ({cnt} шт.) [в «{rub}»]{extra}"
            )
        else:
            subs = self.struct.get(rub, {})
            queries = [q for sb, qs in subs.items() for q in self._awake_filter_queries(rub, sb, qs)]
            self.lbl_right_title.configure(
                text=f"Все запросы рубрики: «{rub}» ({len(queries):,} шт., {len(subs)} подрубрик)"
            )
        if apply_filter:
            self.on_filter_changed()
        else:
            self._render_queries(queries)

    def _refresh_right_panel(self):
        """Перерисовывает правую панель после изменения структуры.

        Раньше все мутаторы звали только populate_tree(), и правый список
        продолжал показывать запросы подрубрики, которой на этом месте уже нет:
        заголовок врал, а следующая операция молча возвращала False без сообщения."""
        rub, sub = self.current_rub, self.current_sub
        if rub is not None and rub not in self.struct:
            rub, sub = None, None
        if rub is not None and sub is not None and sub not in self.struct.get(rub, {}):
            sub = None
        self._show_queries_for(rub, sub, apply_filter=True)

    FILTER_DEBOUNCE_MS = 250

    def _on_filter_key(self, event=None):
        """Откладывает фильтрацию на четверть секунды после последней клавиши.

        Раньше на КАЖДОЕ нажатие заново собирался список запросов рубрики,
        полностью сортировался и перезаливался в таблицу. На большой рубрике это
        ~0,5 с на букву: слово из десяти букв ставило в очередь несколько секунд
        работы, и окно переставало перерисовываться."""
        job = getattr(self, "_filter_job", None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._filter_job = self.after(self.FILTER_DEBOUNCE_MS, self._run_filter)
        return None

    def _run_filter(self):
        self._filter_job = None
        self.on_filter_changed()

    def on_filter_changed(self, event=None):
        pattern = self.entry_filter.get().strip().lower()
        if not self.current_rub:
            self._render_queries([])
            return
        if self.current_sub:
            queries = self._awake_filter_queries(
                self.current_rub, self.current_sub,
                self.struct.get(self.current_rub, {}).get(self.current_sub, []))
        else:
            subs = self.struct.get(self.current_rub, {})
            queries = [q for sb, qs in subs.items()
                       for q in self._awake_filter_queries(self.current_rub, sb, qs)]

        if pattern:
            filtered = [q for q in queries if pattern in q.lower()]
        else:
            filtered = queries
        self._render_queries(filtered)

    def _render_queries(self, queries):
        self._current_raw_queries = list(queries) if queries is not None else []
        for item in self.query_tree.get_children():
            self.query_tree.delete(item)

        if not self._current_raw_queries:
            return

        # В режиме «С нуля» у названия показываются трафик и ссылка только
        # видео, выросших с нуля (а не сумма всех одноимённых видео)
        _qm = self._view_metrics()
        _qu = self._view_urls()
        sort_col = getattr(self, "query_sort_col", None)
        sort_rev = getattr(self, "query_sort_reverse", False)
        sorted_queries = self._current_raw_queries

        # Динамика по запросу/URL считается по тем же выбранным periods (база/цель),
        # что и в дереве слева и в экспорте — единая формула на весь интерфейс.
        prev_idx, last_idx = self._get_period_indices()
        has_dyn = prev_idx is not None and last_idx is not None

        def _row_dyn(q):
            if not has_dyn:
                return 0.0, "-", "dyn_zero"
            vals = _qm.get(q)
            if not vals or len(vals) <= max(prev_idx, last_idx):
                return 0.0, "-", "dyn_zero"
            return self._calc_dynamics(vals[prev_idx], vals[last_idx])

        def _row_delta(q):
            """Абсолютный прирост по запросу: цель минус база, в сырых просмотрах.
            Пересчёт в MAU делается уже при выводе — той же функцией, что и слева."""
            if not has_dyn:
                return None
            vals = _qm.get(q)
            if not vals or len(vals) <= max(prev_idx, last_idx):
                return None
            try:
                return float(vals[last_idx]) - float(vals[prev_idx])
            except (TypeError, ValueError):
                return None

        if sort_col:
            if sort_col == "query":
                sorted_queries = sorted(self._current_raw_queries, key=lambda q: str(q).lower(), reverse=sort_rev)
            elif sort_col == "intent":
                sorted_queries = sorted(self._current_raw_queries, key=lambda q: str(self.intents_map.get(q, "")).lower(), reverse=sort_rev)
            elif sort_col == "url":
                sorted_queries = sorted(self._current_raw_queries, key=lambda q: str(_qu.get(q, "")).lower(), reverse=sort_rev)
            elif sort_col == "dyn":
                sorted_queries = sorted(self._current_raw_queries, key=lambda q: _row_dyn(q)[0], reverse=sort_rev)
            elif sort_col == "delta":
                # ВАЖНО: эта ветка должна идти ДО startswith("q") — иначе там
                # сработает int("delta") и сортировка молча не применится
                sorted_queries = sorted(self._current_raw_queries,
                                        key=lambda q: (_row_delta(q) or 0.0), reverse=sort_rev)
            elif sort_col.startswith("q"):
                try:
                    idx = int(sort_col[1:])
                    sorted_queries = sorted(
                        self._current_raw_queries,
                        key=lambda q: (_qm.get(q, ())[idx]
                                       if _qm.get(q) and len(_qm.get(q)) > idx else 0),
                        reverse=sort_rev
                    )
                except Exception:
                    pass

        display_limit = 3000
        self._queries_total_in_view = len(sorted_queries)   # для честной подписи в меню
        n_metrics = len(getattr(self, "metric_cols", []))
        has_url = bool(getattr(self, "query_url", None))
        for q in sorted_queries[:display_limit]:
            intent_label = self.intents_map.get(q, "-")
            row = [q, intent_label]
            if n_metrics:
                vals = _qm.get(q)
                # Галочка MAU здесь НЕ применялась: в шапке стояло «(MAU)», в дереве
                # слева и в подписи значения были пересчитаны, а в самих строках
                # оставался сырой трафик. Считаем той же функцией, что и слева.
                row += [f"{int(round(self._mau(v))):,}".replace(",", " ") if vals else "-"
                        for v in (vals if vals else range(n_metrics))]
            row_tag = "dyn_zero"
            if has_dyn:
                _, dyn_str, row_tag = _row_dyn(q)
                row.append(dyn_str)
                d = _row_delta(q)
                if d is None:
                    row.append("-")
                else:
                    dv = int(round(self._mau(d)))
                    row.append(f"+{dv:,}".replace(",", " ") if dv > 0
                               else f"{dv:,}".replace(",", " "))
            if has_url:
                row.append(_qu.get(q, "-"))
            self.query_tree.insert("", "end", values=tuple(row), tags=(row_tag,))

        if len(sorted_queries) > display_limit:
            self.set_status_text(f"Отображаются первые {display_limit} из {len(sorted_queries):,} запросов (с учетом сортировки).")

    # =================================================================
    #  МОДАЛЬНЫЕ ОКНА ИИ-СЦЕНАРИЕВ
    # =================================================================

    # --- СЦЕНАРИЙ А: Разбор "Разного" ---
    def open_ai_dissolve_modal(self):
        if not self.struct:
            messagebox.showwarning("Внимание", "Сначала выполните базовую кластеризацию запросов.")
            return

        cfg, prov, key, model, ai_threads, ai_batch = self._ai_params()
        if not key:
            messagebox.showwarning("API-ключ не задан", "Перейдите во вкладку «3. Настройки» и укажите API-ключ ИИ.")
            return

        top = ctk.CTkToplevel(self)
        self._apply_window_icon(top)
        top.title("🤖 ИИ-разбор группы «Разное»")
        top.geometry("560x440")
        top.transient(self)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text="Интеллектуальный разбор группы «Разное»",
            font=ctk.CTkFont(size=15, weight="bold")
        ).pack(padx=20, pady=(15, 5))

        ctk.CTkLabel(
            top,
            text=f"Провайдер: {prov} | Модель: {model} | Потоков: {cfg.get('num_threads', 2)}",
            font=ctk.CTkFont(size=12), text_color="#17a2b8"
        ).pack(padx=20, pady=(0, 10))

        rub_options = ["Все рубрики"] + list(self.struct.keys())
        combo_rub = ctk.CTkOptionMenu(top, values=rub_options, width=340)
        if self.current_rub and self.current_rub in rub_options:
            combo_rub.set(self.current_rub)
        combo_rub.pack(padx=20, pady=5)
        CTkToolTip(combo_rub, "Выберите область: разобрать 'разное' во всех рубриках или только в конкретной.")

        lbl_modal_status = ctk.CTkLabel(top, text="Готов к запуску разбора.", font=ctk.CTkFont(size=12), text_color="gray")
        lbl_modal_status.pack(padx=20, pady=5)

        modal_progress = ctk.CTkProgressBar(top, height=16)
        modal_progress.pack(fill="x", padx=20, pady=5)
        modal_progress.set(0)

        modal_log = ctk.CTkTextbox(top, height=150, font=ctk.CTkFont(family="Consolas", size=11))
        modal_log.pack(fill="both", expand=True, padx=20, pady=5)

        btn_row = ctk.CTkFrame(top, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(5, 15))

        cancel_ev = threading.Event()

        def do_start():
            btn_start.configure(state="disabled")
            btn_stop.configure(state="normal")
            target_r = None if combo_rub.get() == "Все рубрики" else combo_rub.get()
            cancel_ev.clear()
            modal_log.insert("end", f"[{time.strftime('%H:%M:%S')}] 🚀 Запуск разбора...\n")

            def progress_cb(cur, tot, elapsed, eta, msg):
                def update_p():
                    frac = cur / tot if tot > 0 else 1.0
                    modal_progress.set(frac)
                    lbl_modal_status.configure(text=f"Обработано: {cur}/{tot} ({int(frac*100)}%) | Оставшееся время (ETA): ~{eta} сек.")
                    modal_log.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
                    modal_log.see("end")
                self._modal_after(top, update_p)

            def worker():
                try:
                    new_struct, res_msg = AI.run_ai_dissolve_diffuse(
                        self.struct,
                        target_rubric=target_r,
                        provider=prov,
                        api_key=key,
                        model=model,
                        num_threads=ai_threads,
                        **({"batch_size": ai_batch} if ai_batch else {}),
                        progress_callback=progress_cb,
                        cancel_event=cancel_ev
                    )
                    def on_done():
                        # При отмене движок возвращает исходную структуру и говорит
                        # об этом в сообщении — ничего не применяем и не врём про успех
                        stopped = res_msg.startswith("Разбор остановлен")
                        # Движок отвечает так, когда разбирать было нечего. Раньше
                        # это не было ни «stopped», ни «problem» — интерфейс
                        # рапортовал «✅ Разбор успешно завершен!», делал пустой
                        # снимок и включал кнопку «Отменить».
                        nothing = res_msg.startswith("Нет запросов")
                        if not stopped and not nothing:
                            self._snapshot("ИИ-разбор «разного»")   # можно откатить кнопкой «Отменить»
                            self.struct = new_struct
                            self._invalidate_sums()
                            self.populate_tree()
                            self._refresh_right_panel()
                        # если часть пакетов не удалась — говорим об этом прямо, а не в stderr
                        problem = "Внимание" in res_msg
                        if stopped:
                            status_text, status_color = "■ Остановлено пользователем", "#ffc107"
                        elif nothing:
                            status_text, status_color = "Разбирать нечего", "#8a8a8a"
                        elif problem:
                            status_text, status_color = "⚠ Завершено с замечаниями", "#ffc107"
                        else:
                            status_text, status_color = "✅ Разбор успешно завершен!", "#28a745"
                        lbl_modal_status.configure(text=status_text, text_color=status_color)
                        btn_start.configure(state="normal")
                        btn_stop.configure(state="disabled")
                        modal_log.insert("end", f"\n[+] {res_msg}\n")
                        modal_log.see("end")
                        self.set_status_text("ИИ-разбор остановлен, изменения не применены." if stopped
                                             else "ИИ-разбор завершён. Не понравился результат — «↶ Отменить».")
                    self._modal_after(top, on_done)
                except Exception as e:
                    # str(e) вычисляем ЗДЕСЬ и передаём значением: в Python 3 переменная
                    # e удаляется на выходе из except, и обращение к ней из отложенной
                    # функции давало NameError — окно молча зависало без сообщения.
                    err_msg = str(e)
                    def on_err(err_msg=err_msg):
                        lbl_modal_status.configure(text=f"❌ Ошибка: {err_msg[:80]}", text_color="#dc3545")
                        btn_start.configure(state="normal")
                        btn_stop.configure(state="disabled")
                        modal_log.insert("end", f"\n[!] ОШИБКА: {err_msg}\n")
                    self._modal_after(top, on_err)

            threading.Thread(target=worker, daemon=True).start()

        def do_stop():
            cancel_ev.set()
            lbl_modal_status.configure(text="Остановка...", text_color="orange")
            btn_stop.configure(state="disabled")

        btn_start = ctk.CTkButton(btn_row, text="▶ Начать разбор", fg_color="#28a745", hover_color="#218838", command=do_start)
        btn_start.pack(side="left", padx=(0, 10))

        btn_stop = ctk.CTkButton(btn_row, text="■ Остановить", fg_color="#dc3545", hover_color="#c82333", command=do_stop, state="disabled")
        btn_stop.pack(side="left")

        def close_modal():
            """Закрытие окна = отмена задачи. Раньше окно просто уничтожалось:
            запросы к ИИ продолжали идти и жечь лимит, результат терялся молча."""
            cancel_ev.set()
            top.destroy()

        btn_close = ctk.CTkButton(btn_row, text="Закрыть", fg_color="#444444", hover_color="#555555", command=close_modal)
        btn_close.pack(side="right")
        top.protocol("WM_DELETE_WINDOW", close_modal)

    # --- СЦЕНАРИЙ В: Разметка видео-интентов ---
    def open_ai_intents_modal(self):
        if not self.struct:
            messagebox.showwarning("Внимание", "Сначала выполните базовую кластеризацию запросов.")
            return

        cfg, prov, key, model, ai_threads, ai_batch = self._ai_params()
        if not key:
            messagebox.showwarning("API-ключ не задан", "Перейдите во вкладку «3. Настройки» и укажите API-ключ ИИ.")
            return

        # Собираем все уникальные запросы
        all_queries = list(dict.fromkeys(q for subs in self.struct.values() for qs in subs.values() for q in qs))

        # Предупреждаем о большом объёме: разметка идёт пакетами по 2 потока,
        # и на десятках тысяч запросов это часы работы и заметный расход лимитов.
        # Раньше окно просто показывало число и молча уходило в многочасовой прогон.
        WARN_LIMIT = 5000
        if len(all_queries) > WARN_LIMIT:
            batch = ai_batch or 50
            est_batches = (len(all_queries) + batch - 1) // batch
            est_min = max(1, int(est_batches * 8 / max(1, ai_threads) / 60))
            if not messagebox.askyesno(
                "Большой объём разметки",
                f"К разметке {len(all_queries):,} запросов.\n\n"
                f"Это примерно {est_batches:,} обращений к модели "
                f"(ориентировочно от {est_min} мин и дольше — зависит от модели и лимитов).\n\n"
                f"Совет: выберите нужную рубрику в дереве и размечайте по частям.\n\n"
                f"Продолжить?".replace(",", " ")
            ):
                return

        top = ctk.CTkToplevel(self)
        self._apply_window_icon(top)
        top.title("🏷️ ИИ-разметка видео-интентов")
        top.geometry("560x420")
        top.transient(self)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text=f"Классификация видео-интентов ({len(all_queries):,} запросов)",
            font=ctk.CTkFont(size=15, weight="bold")
        ).pack(padx=20, pady=(15, 5))

        lbl_modal_status = ctk.CTkLabel(
            top,
            text=f"Категории: How-To, Обзор, Геймплей, Шоу, Справка, Покупка.\nПровайдер: {prov} | Потоков: {cfg.get('num_threads', 2)}",
            font=ctk.CTkFont(size=12), text_color="#17a2b8", justify="center"
        )
        lbl_modal_status.pack(padx=20, pady=5)

        modal_progress = ctk.CTkProgressBar(top, height=16)
        modal_progress.pack(fill="x", padx=20, pady=5)
        modal_progress.set(0)

        modal_log = ctk.CTkTextbox(top, height=150, font=ctk.CTkFont(family="Consolas", size=11))
        modal_log.pack(fill="both", expand=True, padx=20, pady=5)

        btn_row = ctk.CTkFrame(top, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(5, 15))

        cancel_ev = threading.Event()

        def do_start():
            btn_start.configure(state="disabled")
            btn_stop.configure(state="normal")
            cancel_ev.clear()
            modal_log.insert("end", f"[{time.strftime('%H:%M:%S')}] 🚀 Запуск разметки интентов...\n")

            def progress_cb(cur, tot, elapsed, eta, msg):
                def update_p():
                    frac = cur / tot if tot > 0 else 1.0
                    modal_progress.set(frac)
                    lbl_modal_status.configure(text=f"Размечено: {cur}/{tot} ({int(frac*100)}%) | Оставшееся время (ETA): ~{eta} сек.")
                    modal_log.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
                    modal_log.see("end")
                self._modal_after(top, update_p)

            def worker():
                try:
                    intent_map, res_msg = AI.run_ai_intent_tagging(
                        all_queries,
                        provider=prov,
                        api_key=key,
                        model=model,
                        num_threads=ai_threads,
                        **({"batch_size": ai_batch} if ai_batch else {}),
                        progress_callback=progress_cb,
                        cancel_event=cancel_ev
                    )
                    def on_done():
                        self.intents_map.update(intent_map)
                        self._apply_tree_columns()
                        if self.current_rub:
                            self._refresh_right_panel()
                        # Раньше здесь всегда горело зелёное «завершена», даже если
                        # половина пакетов провалилась или пользователь нажал «Остановить»
                        stopped = res_msg.startswith("Разметка остановлена")
                        problem = "Внимание" in res_msg
                        if stopped:
                            status_text, status_color = "■ Остановлено пользователем", "#ffc107"
                        elif problem:
                            status_text, status_color = "⚠ Завершено с замечаниями", "#ffc107"
                        else:
                            status_text, status_color = "✅ Разметка интентов завершена!", "#28a745"
                        lbl_modal_status.configure(text=status_text, text_color=status_color)
                        btn_start.configure(state="normal")
                        btn_stop.configure(state="disabled")
                        modal_log.insert("end", f"\n[+] {res_msg}\n")
                        modal_log.see("end")
                        self.set_status_text(f"Разметка интентов: {len(intent_map)} запросов.")
                    self._modal_after(top, on_done)
                except Exception as e:
                    # str(e) вычисляем ЗДЕСЬ и передаём значением: в Python 3 переменная
                    # e удаляется на выходе из except, и обращение к ней из отложенной
                    # функции давало NameError — окно молча зависало без сообщения.
                    err_msg = str(e)
                    def on_err(err_msg=err_msg):
                        lbl_modal_status.configure(text=f"❌ Ошибка: {err_msg[:80]}", text_color="#dc3545")
                        btn_start.configure(state="normal")
                        btn_stop.configure(state="disabled")
                        modal_log.insert("end", f"\n[!] ОШИБКА: {err_msg}\n")
                    self._modal_after(top, on_err)

            threading.Thread(target=worker, daemon=True).start()

        def do_stop():
            cancel_ev.set()
            lbl_modal_status.configure(text="Остановка...", text_color="orange")
            btn_stop.configure(state="disabled")

        btn_start = ctk.CTkButton(btn_row, text="▶ Начать разметку", fg_color="#28a745", hover_color="#218838", command=do_start)
        btn_start.pack(side="left", padx=(0, 10))

        btn_stop = ctk.CTkButton(btn_row, text="■ Остановить", fg_color="#dc3545", hover_color="#c82333", command=do_stop, state="disabled")
        btn_stop.pack(side="left")

        def close_modal():
            """Закрытие окна = отмена задачи. Раньше окно просто уничтожалось:
            запросы к ИИ продолжали идти и жечь лимит, результат терялся молча."""
            cancel_ev.set()
            top.destroy()

        btn_close = ctk.CTkButton(btn_row, text="Закрыть", fg_color="#444444", hover_color="#555555", command=close_modal)
        btn_close.pack(side="right")
        top.protocol("WM_DELETE_WINDOW", close_modal)

    # --- СЦЕНАРИЙ Б: Генератор RegEx-правил ---
    def open_ai_regex_modal(self):
        if not self.current_rub or not self.current_sub:
            messagebox.showwarning("Внимание", "Выберите подрубрику в левом дереве, для которой хотите сгенерировать RegEx.")
            return

        cfg, prov, key, model, ai_threads, ai_batch = self._ai_params()
        if not key:
            messagebox.showwarning("API-ключ не задан", "Перейдите во вкладку «3. Настройки» и укажите API-ключ ИИ.")
            return

        queries = self.struct.get(self.current_rub, {}).get(self.current_sub, [])
        if not queries:
            messagebox.showwarning("Внимание", "В выбранной подрубрике нет запросов.")
            return

        top = ctk.CTkToplevel(self)
        self._apply_window_icon(top)
        top.title("⚡ ИИ-генератор RegEx-правил")
        top.geometry("600x480")
        top.transient(self)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text=f"Генератор RegEx для: «{self.current_sub}»",
            font=ctk.CTkFont(size=15, weight="bold")
        ).pack(padx=20, pady=(15, 5))

        ctk.CTkLabel(
            top,
            text=f"Рубрика: «{self.current_rub}» (примеров запросов: {len(queries)})",
            font=ctk.CTkFont(size=12), text_color="#17a2b8"
        ).pack(padx=20, pady=(0, 10))

        # Поле вывода сгенерированного правила
        ctk.CTkLabel(top, text="Сгенерированный RegEx шаблон:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=20, pady=(5, 2))
        entry_pattern = ctk.CTkEntry(top, font=ctk.CTkFont(family="Consolas", size=12), height=34)
        entry_pattern.pack(fill="x", padx=20, pady=(0, 5))

        lbl_stats = ctk.CTkLabel(top, text="Нажмите «✨ Сгенерировать правило» для анализа запросов.", font=ctk.CTkFont(size=12), text_color="gray")
        lbl_stats.pack(anchor="w", padx=20, pady=2)

        lbl_expl = ctk.CTkLabel(top, text="", font=ctk.CTkFont(size=11), text_color="#aaaaaa", justify="left", wraplength=550)
        lbl_expl.pack(anchor="w", padx=20, pady=5)

        btn_row = ctk.CTkFrame(top, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(15, 15))

        def do_generate():
            btn_gen.configure(state="disabled", text="⏳ Анализ...")
            lbl_stats.configure(text="ИИ анализирует словоформы и генерирует шаблон...", text_color="#17a2b8")

            def worker():
                try:
                    res = AI.run_ai_regex_generator(
                        self.current_sub,
                        queries,
                        provider=prov,
                        api_key=key,
                        model=model
                    )
                    def on_done():
                        entry_pattern.delete(0, "end")
                        entry_pattern.insert(0, res["pattern"])
                        lbl_stats.configure(
                            text=f"✅ Охват: {res['matched_count']}/{res['total_samples']} запросов ({res['accuracy_pct']}%)",
                            text_color="#28a745"
                        )
                        lbl_expl.configure(text=f"Пояснение: {res['explanation']}")
                        btn_gen.configure(state="normal", text="✨ Сгенерировать заново")
                        btn_save_rule.configure(state="normal")
                    self._modal_after(top, on_done)
                except Exception as e:
                    # см. комментарий выше: e недоступна из отложенной функции
                    err_msg = str(e)
                    def on_err(err_msg=err_msg):
                        lbl_stats.configure(text=f"❌ Ошибка: {err_msg}", text_color="#dc3545")
                        btn_gen.configure(state="normal", text="✨ Сгенерировать")
                    self._modal_after(top, on_err)

            threading.Thread(target=worker, daemon=True).start()

        def do_save_rule():
            pat = entry_pattern.get().strip()
            if not pat:
                return
            ok, msg = G.append_subrule_to_code(self.current_rub, self.current_sub, pat)
            if ok:
                messagebox.showinfo("Успех", msg)
                top.destroy()
            else:
                messagebox.showerror("Ошибка сохранения", msg)

        btn_gen = ctk.CTkButton(btn_row, text="✨ Сгенерировать правило", fg_color="#17a2b8", hover_color="#138496", command=do_generate)
        btn_gen.pack(side="left", padx=(0, 10))

        btn_save_rule = ctk.CTkButton(btn_row, text="💾 Вшить в group_queries.py", fg_color="#28a745", hover_color="#218838", command=do_save_rule, state="disabled")
        btn_save_rule.pack(side="left")

        btn_close = ctk.CTkButton(btn_row, text="Закрыть", fg_color="#444444", hover_color="#555555", command=top.destroy)
        btn_close.pack(side="right")

    # =================================================================
    #  ОПЕРАЦИИ РУЧНОЙ ПРАВКИ (ДИАЛОГИ)
    # =================================================================
    def _on_tree_double_click(self, event):
        """Двойной клик: по подрубрике — переименование, по рубрике — раскрыть/свернуть.
        Раньше он всегда открывал переименование, и на строке рубрики пользователь
        получал предупреждение «Сначала выберите подрубрику» вместо разворачивания."""
        item = self.res_tree.identify_row(event.y)
        if not item:
            return
        if not self.res_tree.parent(item):
            self.res_tree.item(item, open=not self.res_tree.item(item, "open"))
            return "break"
        self.rename_sub_dialog()
        return "break"

    def rename_sub_dialog(self):
        if not self.current_rub or not self.current_sub:
            messagebox.showwarning("Внимание", "Сначала выберите подрубрику для переименования.")
            return

        old_name = self.current_sub
        dialog = ctk.CTkInputDialog(
            text=f"Введите новое название для подрубрики «{old_name}»:",
            title="Переименование подрубрики"
        )
        new_name = dialog.get_input()
        if not new_name or not new_name.strip() or new_name.strip() == old_name:
            return

        new_name = new_name.strip()
        subs = self.struct.get(self.current_rub, {})
        if new_name in subs:
            messagebox.showerror("Ошибка", f"Подрубрика «{new_name}» уже существует в рубрике «{self.current_rub}».")
            return

        self.rename_subrubric(self.current_rub, old_name, new_name)
        self.current_sub = new_name

    def new_rubric_dialog(self):
        dialog = ctk.CTkInputDialog(
            text="Введите название новой рубрики:",
            title="Создание рубрики"
        )
        name = dialog.get_input()
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.struct:
            messagebox.showerror("Ошибка", f"Рубрика «{name}» уже существует.")
            return

        self.struct[name] = OrderedDict([("разное", [])])
        self._invalidate_sums()
        self.populate_tree()
        self.set_status_text(f"Создана новая рубрика «{name}».")

    def move_sub_dialog(self):
        if not self.current_rub or not self.current_sub:
            messagebox.showwarning("Внимание", "Сначала выберите подрубрику для перемещения.")
            return

        rubrics = [r for r in self.struct.keys() if r != self.current_rub]
        if not rubrics:
            messagebox.showinfo("Информация", "Нет других рубрик для перемещения.")
            return

        top = ctk.CTkToplevel(self)
        self._apply_window_icon(top)
        top.title("Перемещение подрубрики")
        top.geometry("450x220")
        top.transient(self)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text=f"Переместить подрубрику «{self.current_sub}»\nиз рубрики «{self.current_rub}» в:",
            font=ctk.CTkFont(size=13, weight="bold")
        ).pack(padx=20, pady=(20, 10))

        combo = ctk.CTkOptionMenu(top, values=rubrics, width=300)
        combo.pack(padx=20, pady=10)

        def do_move():
            dst_rub = combo.get()
            # current_rub меняем только если перенос действительно состоялся,
            # иначе выбор начинал указывать на рубрику без этой подрубрики
            if self.move_subrubric(self.current_rub, self.current_sub, dst_rub):
                self.current_rub = dst_rub
                self._refresh_right_panel()
            top.destroy()

        btn_apply = ctk.CTkButton(top, text="Переместить", fg_color="#28a745", hover_color="#218838", command=do_move)
        btn_apply.pack(padx=20, pady=(10, 20))

    def move_queries_dialog(self):
        selected_items = self.query_tree.selection()
        if not selected_items:
            messagebox.showwarning("Внимание", "Выделите в правом списке запросы, которые хотите переместить.")
            return
        if not self.current_rub or not self.current_sub:
            messagebox.showwarning("Внимание", "Выберите подрубрику слева.")
            return

        selected_qs = [self.query_tree.item(item, "values")[0] for item in selected_items]

        top = ctk.CTkToplevel(self)
        self._apply_window_icon(top)
        top.title("Перемещение запросов")
        top.geometry("480x280")
        top.transient(self)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text=f"Переместить {len(selected_qs)} выбранных запросов в:",
            font=ctk.CTkFont(size=13, weight="bold")
        ).pack(padx=20, pady=(15, 10))

        rub_list = list(self.struct.keys())
        combo_rub = ctk.CTkOptionMenu(top, values=rub_list, width=320)
        combo_rub.set(self.current_rub)
        combo_rub.pack(padx=20, pady=6)

        sub_list = list(self.struct.get(self.current_rub, {}).keys())
        combo_sub = ctk.CTkOptionMenu(top, values=sub_list, width=320)
        # Раньше подставлялась ПЕРВАЯ подрубрика рубрики: если это и была текущая,
        # «Подтвердить перенос» просто закрывал окно и ничего не делал
        default_sub = next((x for x in sub_list if x != self.current_sub), None)
        if default_sub:
            combo_sub.set(default_sub)
        combo_sub.pack(padx=20, pady=6)

        def on_rub_change(choice):
            subs = list(self.struct.get(choice, {}).keys())
            combo_sub.configure(values=subs)
            if subs:
                combo_sub.set(subs[0])

        combo_rub.configure(command=on_rub_change)

        def do_move_queries():
            dst_rub = combo_rub.get()
            dst_sub = combo_sub.get()
            if dst_rub == self.current_rub and dst_sub == self.current_sub:
                top.destroy()
                return

            self.move_queries(self.current_rub, self.current_sub, dst_rub, dst_sub, selected_qs)
            self._refresh_right_panel()
            top.destroy()

        btn_confirm = ctk.CTkButton(top, text="Подтвердить перенос", fg_color="#28a745", hover_color="#218838", command=do_move_queries)
        btn_confirm.pack(padx=20, pady=(15, 15))

    def merge_dialog(self):
        if not self.current_rub or not self.current_sub:
            messagebox.showwarning("Внимание", "Сначала выберите подрубрику, которую хотите объединить.")
            return

        other_subs = [s for s in self.struct.get(self.current_rub, {}).keys() if s != self.current_sub]
        if not other_subs:
            messagebox.showinfo("Информация", "В этой рубрике нет других подрубрик для объединения.")
            return

        top = ctk.CTkToplevel(self)
        self._apply_window_icon(top)
        top.title("Объединение подрубрик")
        top.geometry("450x220")
        top.transient(self)
        top.grab_set()

        ctk.CTkLabel(
            top,
            text=f"Объединить подрубрику «{self.current_sub}»\nс подрубрикой:",
            font=ctk.CTkFont(size=13, weight="bold")
        ).pack(padx=20, pady=(15, 10))

        combo = ctk.CTkOptionMenu(top, values=other_subs, width=300)
        combo.pack(padx=20, pady=10)

        def do_merge():
            target_sub = combo.get()
            res = messagebox.askyesno(
                "Подтверждение",
                f"Все запросы из «{self.current_sub}» будут перемещены в «{target_sub}», а подрубрика «{self.current_sub}» удалена.\nПродолжить?"
            )
            if not res:
                return

            self.merge_subrubric(self.current_rub, self.current_sub, self.current_rub, target_sub)
            self.current_sub = target_sub
            self._refresh_right_panel()
            top.destroy()

        btn_apply = ctk.CTkButton(top, text="Объединить", fg_color="#28a745", hover_color="#218838", command=do_merge)
        btn_apply.pack(padx=20, pady=(10, 20))

    # =================================================================
    #  ЭКСПОРТ ДАННЫХ
    # =================================================================
    def _snapshot_struct(self):
        """Копия структуры для фонового экспорта.

        Снимается В ГЛАВНОМ ПОТОКЕ. Раньше воркер экспорта перебирал живой
        self.struct, а кнопки правки дерева и перетаскивание мышью на время
        выгрузки не блокировались: правка в этот момент давала
        RuntimeError: dictionary changed size during iteration (файл не сохранён),
        а в неудачном случае — отчёт наполовину из старой структуры."""
        return OrderedDict((rub, OrderedDict((sub, list(qs)) for sub, qs in subs.items()))
                           for rub, subs in self.struct.items())

    def _export_dataframe(self, force_all=False, source=None, intents=None):
        """force_all=True — игнорировать фильтр тренда и взять все данные.
        Нужно для листа «ТОП тематик»: отчёт о росте нельзя считать по выборке
        «Упавшие», иначе «топ выросших» построится по просевшим темам.

        source — снимок структуры (см. _snapshot_struct).
        intents — снимок intents_map, снятый в главном потоке. Живой словарь
        брать нельзя: ИИ-разметка интентов дополняет его прямо во время
        выгрузки, а pandas .map() перебирает переданный словарь — экспорт
        падал с «dictionary changed size during iteration», файл не
        сохранялся."""
        base = self.struct if source is None else source
        # «С нуля» (v1.18.2) — по каждому видео: берём всё дерево и ниже
        # оставляем строки, у которых СВОЯ база 0 и цель > 0. Через фильтр
        # структуры по названиям нельзя: у одноимённых видео в выгрузку могла бы
        # попасть не та копия.
        awake_rows = (not force_all) and getattr(self, "trend_mode", "all") == "awake"
        active_struct = base if (force_all or awake_rows) else self._get_active_filtered_struct(source=base)
        intents_map = self.intents_map if intents is None else intents
        src = getattr(self, "source_out", None)
        has_src = src is not None and len(src)
        # Очередь строк src на каждый уникальный текст "Запрос": одинаковые
        # заголовки у РАЗНЫХ видео (обычное дело для видео-контента) не
        # должны схлопываться в одну строку ниже — каждому вхождению текста в
        # дереве нужна СВОЯ физическая строка src (со своим url/просмотрами).
        row_queues = defaultdict(deque)
        if has_src:
            for idx, q in zip(src.index, src["Запрос"]):
                row_queues[q].append(idx)

        rows = []
        assigned_idx = []
        rub_id = 0
        has_intents = bool(intents_map)
        for rub, subs in active_struct.items():
            sub_id = 0
            for sub, qs in subs.items():
                ex = self.examples.get((rub, sub), "")
                for q in qs:
                    row_data = {
                        "Запрос": q,
                        "ID рубрики": rub_id,
                        "Основная рубрика": rub,
                        "ID подрубрики": sub_id,
                        "Подрубрика": sub,
                        "Пример подрубрики": ex
                    }
                    if has_intents:
                        row_data["Интент"] = intents_map.get(q, "-")
                    rows.append(row_data)
                    if has_src:
                        q_queue = row_queues.get(q)
                        assigned_idx.append(q_queue.popleft() if q_queue else None)
                sub_id += 1
            rub_id += 1

        out = pd.DataFrame(rows)
        if out.empty:
            return out, pd.DataFrame()

        # Если есть исходная таблица от движка — берём ЕЁ строки (у каждой свой url и
        # свои просмотры) и переразмечаем по текущему дереву. Пересборка из дерева
        # теряла трафик и ссылки, а в режиме дублей задваивала просмотры.
        #
        # Разметку рубрики/подрубрики берём НЕ через .map() по тексту "Запрос":
        # у одинаковых по тексту заголовков видео разные физические строки
        # могут лежать в РАЗНЫХ рубриках (например, пользователь вручную
        # перенёс одно из нескольких одноимённых видео в другую подрубрику).
        # .map() присвоил бы ВСЕМ строкам с этим текстом рубрику первой
        # попавшейся (drop_duplicates оставлял одну метку на текст), стирая
        # ручную разметку остальных копий. Вместо этого выше уже разложили
        # строки дерева по очереди строк src того же текста — здесь просто
        # забираем их в этом порядке.
        keys = ["ID рубрики", "Основная рубрика", "ID подрубрики",
                "Подрубрика", "Пример подрубрики"]
        if has_src:
            valid = [i for i, idx in enumerate(assigned_idx) if idx is not None]
            if valid:
                keep = [c for c in src.columns if c not in keys + ["Интент"]]
                merged = src.loc[[assigned_idx[i] for i in valid], keep].reset_index(drop=True)
                for col in keys:
                    merged[col] = [rows[i][col] for i in valid]
                if has_intents:
                    merged["Интент"] = [rows[i].get("Интент", "-") for i in valid]
                order = ["Запрос"] + keys + (["Интент"] if has_intents else [])
                out = merged[order + [c for c in merged.columns if c not in order]]
                out = out[out["Основная рубрика"].notna()]
                out = out.sort_values(["ID рубрики", "ID подрубрики", "Запрос"]).reset_index(drop=True)

        # Динамика по каждой отдельной строке (запросу/URL) — те же periods
        # (база/цель), что выбраны в интерфейсе, и та же формула, что в дереве
        # слева и в списке запросов подрубрики. Раньше на лист «Запросы» она
        # не попадала — только в сводные листы.
        prev_idx, last_idx = self._get_period_indices()
        if prev_idx is not None and last_idx is not None:
            col_prev = self.metric_cols[prev_idx]
            col_last = self.metric_cols[last_idx]
            if col_prev in out.columns and col_last in out.columns:
                dyn_col_name = f"Динамика ({col_last} к {col_prev}), %"
                out[dyn_col_name] = [self._calc_dynamics(p, l)[1]
                                     for p, l in zip(out[col_prev], out[col_last])]

        if awake_rows and prev_idx is not None and last_idx is not None:
            _cp, _cl = self.metric_cols[prev_idx], self.metric_cols[last_idx]
            if _cp in out.columns and _cl in out.columns:
                out = out[self._awake_row_mask(out, _cp, _cl).to_numpy()].reset_index(drop=True)
            if out.empty:
                return out, pd.DataFrame()

        summ = out.groupby(keys).size().reset_index(name="Запросов")
        # Колонки консолей исключаем из Σ-сводки: складывать позиции бессмысленно
        # (для них есть отдельный лист «Видимость по рубрикам» со средними).
        num_meta = [c for c in out.columns
                    if c not in keys + ["Запрос", "Интент"] + SC.SC_COLS
                    and pd.api.types.is_numeric_dtype(out[c])]
        if num_meta:
            agg = out.groupby(keys)[num_meta].sum().reset_index()
            agg = agg.rename(columns={c: f"\u03a3 {c}" for c in num_meta})
            summ = summ.merge(agg, on=keys)
            tot = next((f"\u03a3 {c}" for c in num_meta
                        if any(k in str(c).lower() for k in ("total", "итог", "всего"))),
                       f"\u03a3 {num_meta[-1]}")
            grand = summ[tot].sum()
            if grand:
                summ["Доля трафика, %"] = (100 * summ[tot] / grand).round(2)

            # Расчет динамики в сводной таблице с учетом выбранных пользователем периодов
            prev_idx, last_idx = self._get_period_indices()
            if prev_idx is not None and last_idx is not None:
                p_prev = f"\u03a3 {self.metric_cols[prev_idx]}"
                p_last = f"\u03a3 {self.metric_cols[last_idx]}"
                if p_prev in summ.columns and p_last in summ.columns:
                    dyn_list = [self._calc_dynamics(p, l)[1]
                                for p, l in zip(summ[p_prev], summ[p_last])]
                    col_name = f"Динамика ({self.metric_cols[last_idx]} к {self.metric_cols[prev_idx]}), %"
                    summ[col_name] = dyn_list

            summ = summ.sort_values(["ID рубрики", tot], ascending=[True, False])
        else:
            summ = summ.sort_values(["ID рубрики", "Запросов"], ascending=[True, False])
        return out, summ

    def _set_export_ui_state(self, exporting=True, is_xlsx=True):
        self.is_exporting = exporting
        if exporting:
            if hasattr(self, "btn_exp_xlsx"):
                self.btn_exp_xlsx.configure(state="disabled", text="⏳ Экспорт XLSX..." if is_xlsx else "💾 ВЫГРУЗИТЬ РЕЗУЛЬТАТ (XLSX)")
            if hasattr(self, "btn_exp_csv"):
                self.btn_exp_csv.configure(state="disabled", text="⏳ Экспорт CSV..." if not is_xlsx else "📥 Экспорт в CSV")
        else:
            if hasattr(self, "btn_exp_xlsx"):
                self.btn_exp_xlsx.configure(state="normal", text="💾 ВЫГРУЗИТЬ РЕЗУЛЬТАТ (XLSX)")
            if hasattr(self, "btn_exp_csv"):
                self.btn_exp_csv.configure(state="normal", text="📥 Экспорт в CSV")

    def export_xlsx(self):
        if self.is_exporting or self.is_session_io:
            # is_session_io тоже: загрузка сессии в этот момент заменяет
            # metric_cols и всю структуру, а воркер экспорта индексирует
            # metric_cols по ходу дела — экспорт падал с IndexError
            messagebox.showinfo("Экспорт", "В данный момент уже выполняется сохранение файла в фоновом режиме. Пожалуйста, подождите завершения.")
            return
        if not self.struct:
            messagebox.showwarning("Внимание", "Нет данных для экспорта на текущей вкладке.")
            return

        sheet_suffix = ""
        init_name = G.OUTPUT_XLSX
        if self.trend_mode == "grown":
            sheet_suffix = " (Выросшие)"
            init_name = "Запросы_выросшие.xlsx"
        elif self.trend_mode == "fallen":
            sheet_suffix = " (Упавшие)"
            init_name = "Запросы_упавшие.xlsx"
        elif self.trend_mode == "zero":
            sheet_suffix = " (Нулевые)"
            init_name = "Запросы_нулевые.xlsx"
        elif self.trend_mode == "flat":
            sheet_suffix = " (Без изменений)"
            init_name = "Запросы_без_изменений.xlsx"
        elif self.trend_mode == "awake":
            sheet_suffix = " (С нуля)"
            init_name = "Запросы_с_нуля.xlsx"

        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Книга Excel", "*.xlsx")],
            initialfile=init_name,
            initialdir=USER_DIR
        )
        if not path:
            return

        mode_desc = self._trend_mode_desc()

        self._set_export_ui_state(exporting=True, is_xlsx=True)
        self.set_status_text(f"⏳ Формирование XLSX-отчета{mode_desc}... Пожалуйста, подождите.")

        # Настройки отчёта и интенты снимаем ЗДЕСЬ, в главном потоке:
        # _read_report_settings() читает поля ввода (это вызов Tcl, из
        # постороннего потока он ненадёжен и гасился общим except — MAU в
        # книге молча считался по умолчанию 0.61 вместо введённого),
        # а intents_map воркер перебирает через pandas .map() и параллельная
        # ИИ-разметка роняла экспорт с «dictionary changed size».
        threading.Thread(
            target=self._run_async_export,
            args=(True, path, sheet_suffix, mode_desc, self._snapshot_struct(),
                  self._read_report_settings(), dict(self.intents_map)),
            daemon=True
        ).start()

    def export_csv(self):
        if self.is_exporting or self.is_session_io:
            messagebox.showinfo("Экспорт", "В данный момент уже выполняется сохранение файла в фоновом режиме. Пожалуйста, подождите завершения.")
            return
        if not self.struct:
            messagebox.showwarning("Внимание", "Нет данных для экспорта на текущей вкладке.")
            return

        init_name = G.OUTPUT_CSV
        if self.trend_mode == "grown":
            init_name = "Запросы_выросшие.csv"
        elif self.trend_mode == "fallen":
            init_name = "Запросы_упавшие.csv"
        elif self.trend_mode == "zero":
            init_name = "Запросы_нулевые.csv"
        elif self.trend_mode == "flat":
            init_name = "Запросы_без_изменений.csv"
        elif self.trend_mode == "awake":
            init_name = "Запросы_с_нуля.csv"

        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV файл (UTF-8)", "*.csv")],
            initialfile=init_name,
            initialdir=USER_DIR
        )
        if not path:
            return

        mode_desc = self._trend_mode_desc()

        self._set_export_ui_state(exporting=True, is_xlsx=False)
        self.set_status_text(f"⏳ Запись CSV-отчета{mode_desc}... Пожалуйста, подождите.")

        threading.Thread(
            target=self._run_async_export,
            args=(False, path, "", mode_desc, self._snapshot_struct(),
                  self._read_report_settings(), dict(self.intents_map)),
            daemon=True
        ).start()

    def _run_async_export(self, is_xlsx, path, sheet_suffix, mode_desc, snapshot=None,
                          report_settings=None, intents_snapshot=None):
        """Фоновый воркер экспорта данных (не блокирует интерфейс).

        report_settings и intents_snapshot передаются ИЗ ГЛАВНОГО ПОТОКА —
        воркер не читает ни поля ввода, ни живой intents_map (см. комментарий
        на месте запуска потока)."""
        try:
            out, summ = self._export_dataframe(source=snapshot, intents=intents_snapshot)
            if out.empty:
                self.after(0, lambda: self._on_export_error("Нет данных для экспорта."))
                return

            # Колонки индексации по архиву Вебмастера — не-операция, если
            # индекс не загружен кнопкой «🌐 Индексация» (см. ниже). summ уже
            # посчитан выше и это НЕ трогает: там суммируются только числовые
            # колонки metric_cols, текстовые статусы туда не попадают.
            out = self._apply_webmaster_columns(out)

            dyn_pair = None
            prev_idx, last_idx = self._get_period_indices()
            if prev_idx is not None and last_idx is not None:
                dyn_pair = (self.metric_cols[prev_idx], self.metric_cols[last_idx])
            if report_settings:
                mau_coef, top_n = report_settings
            else:
                # запасной путь для вызовов без снимка настроек
                mau_coef, top_n = getattr(self, "mau_coef", G.MAU_COEF), 10

            # Полные данные (без фильтра тренда) считаем один раз на все листы,
            # которым нужны все сегменты сразу.
            _full_cache = {}

            def _get_out_full():
                if "v" not in _full_cache:
                    if self.trend_mode == "all":
                        _full_cache["v"] = out
                    else:
                        _of, _ = self._export_dataframe(force_all=True, source=snapshot,
                                                        intents=intents_snapshot)
                        _full_cache["v"] = self._apply_webmaster_columns(_of)
                return _full_cache["v"]

            if is_xlsx:
                # Лист «Видимость по рубрикам» — только если данные консолей загружены
                extra = []
                try:
                    vis = SC.visibility_summary(out)
                    if vis is not None and len(vis):
                        extra.append(("Видимость по рубрикам", vis))
                except Exception as e:
                    G.log(f"  [!] Не удалось собрать видимость: {e}")
                # Индексация по архиву Вебмастера — два листа, только если
                # индекс загружен. Отдельными листами, а не поверх «Свод по
                # рубрикам», чтобы ничего не менять в уже проверенном коде
                # построения этого листа.
                try:
                    idx_url_df = self._build_indexation_url_sheet(out)
                    if idx_url_df is not None and len(idx_url_df):
                        extra.append(("Индексация по URL", idx_url_df))
                        idx_rub_df = self._build_indexation_rubric_sheet(idx_url_df)
                        if idx_rub_df is not None and len(idx_rub_df):
                            extra.append(("Индексация по рубрикам", idx_rub_df))
                    # «По трендам» — ВСЕГДА по полным данным, а не по текущему
                    # фильтру «Все/Выросшие/Упавшие/Нулевые» слева: иначе при
                    # включённом фильтре в отчёте остался бы только один
                    # сегмент из четырёх — а это как раз лист, который должен
                    # показать все четыре сразу, без ручного переключения
                    # фильтра и повторных выгрузок.
                    idx_url_for_trend = idx_url_df
                    if self.trend_mode != "all":
                        out_full = _get_out_full()
                        idx_url_for_trend = self._build_indexation_url_sheet(out_full)
                    idx_trend_df = self._build_indexation_trend_sheet(idx_url_for_trend, struct_snapshot=snapshot)
                    if idx_trend_df is not None and len(idx_trend_df):
                        extra.append(("Индексация по трендам", idx_trend_df))
                except Exception as e:
                    G.log(f"  [!] Не удалось собрать отчёт по индексации: {e}")
                # «Выросли с нуля» — два листа, ВСЕГДА по полным данным (как и
                # «Индексация по трендам»): список нужен независимо от того,
                # какой фильтр включён слева.
                try:
                    awake_vid, awake_themes = self._build_awake_sheets(_get_out_full())
                    if awake_vid is not None and len(awake_vid):
                        extra.append(("С нуля (видео)", awake_vid))
                    if awake_themes is not None and len(awake_themes):
                        extra.append(("С нуля (темы)", awake_themes))
                except Exception as e:
                    G.log(f"  [!] Не удалось собрать листы «Выросли с нуля»: {e}")
                # ТОП тематик считаем по ПОЛНЫМ данным: если на экране включён
                # фильтр тренда, отчёт о росте по нему строить нельзя
                top_summ = None
                if self.trend_mode != "all":
                    try:
                        _, top_summ = self._export_dataframe(force_all=True, source=snapshot,
                                                            intents=intents_snapshot)
                    except Exception as e:
                        G.log(f"  [!] Не удалось собрать данные для ТОП тематик: {e}")
                G.save_outputs(out, summ, xlsx_path=path, csv_path=None, sheet_suffix=sheet_suffix,
                               dyn_pair=dyn_pair, extra_sheets=extra,
                               top_summ=top_summ, mau_coef=mau_coef, top_n=top_n)
            else:
                top_summ = None
                if self.trend_mode != "all":
                    try:
                        _, top_summ = self._export_dataframe(force_all=True, source=snapshot,
                                                            intents=intents_snapshot)
                    except Exception:
                        pass
                G.save_outputs(out, summ, xlsx_path=None, csv_path=path, dyn_pair=dyn_pair,
                               top_summ=top_summ, mau_coef=mau_coef, top_n=top_n)

            row_count = len(out)
            self.after(0, lambda: self._on_export_success(path, is_xlsx, mode_desc, row_count))
        except Exception as e:
            import traceback
            err_details = f"{e}\n\n{traceback.format_exc()}"
            self.after(0, lambda: self._on_export_error(err_details))

    def _on_export_success(self, path, is_xlsx, mode_desc, row_count):
        self._set_export_ui_state(exporting=False)
        fmt = "XLSX" if is_xlsx else "CSV"
        self.set_status_text(f"Экспорт в {fmt}{mode_desc} успешно завершен: {os.path.basename(path)} ({row_count:,} строк)".replace(",", " "))
        messagebox.showinfo("Успех", f"Результаты текущей вкладки ({row_count:,} строк) сохранены в файл:\n{path}".replace(",", " "))

    def _on_export_error(self, err_msg):
        self._set_export_ui_state(exporting=False)
        self.set_status_text("Ошибка при экспорте данных.")
        messagebox.showerror("Ошибка экспорта", f"Не удалось сохранить файл:\n{err_msg}")

    # =================================================================
    #  СЕССИЯ КЛАСТЕРИЗАЦИИ (сохранить/загрузить без повторной кластеризации)
    # =================================================================
    #
    # Формат сознательно совпадает с обычным CSV-экспортом («Запрос», «ID рубрики»,
    # «Основная рубрика», «ID подрубрики», «Подрубрика», «Пример подрубрики»,
    # метрики, «Ссылка», «Интент»). Плюсы: ничего нового в group_queries.py не
    # понадобилось, файл человекочитаем в Excel, а обычный экспорт можно открыть
    # как сессию. Рядом кладётся маленький <имя>.session.json с настройками
    # (коэффициент MAU, выбранные периоды, показывать ли MAU) — если его нет
    # (например, загружаете обычный экспорт), сессия всё равно загрузится, просто
    # с настройками по умолчанию.
    #
    # ВАЖНО: оба файла сохраняются туда, куда укажет пользователь в диалоге
    # (по умолчанию — рядом с программой, USER_DIR) — никаких скрытых папок.
    def save_session(self):
        if self.is_exporting or self.is_session_io:
            messagebox.showinfo("Сессия", "Дождитесь завершения текущей операции сохранения/экспорта.")
            return
        if not self.struct:
            messagebox.showwarning("Внимание", "Нечего сохранять — сначала выполните кластеризацию.")
            return

        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("Сессия кластеризации (CSV)", "*.csv")],
            initialfile="сессия_кластеризации.csv",
            initialdir=USER_DIR
        )
        if not path:
            return

        self._set_session_ui_state(busy=True, action="save")
        self.set_status_text("⏳ Сохранение сессии... Пожалуйста, подождите.")

        threading.Thread(
            target=self._run_async_save_session,
            args=(path, self._snapshot_struct(), dict(self.intents_map)),
            daemon=True
        ).start()

    def _run_async_save_session(self, csv_path, snapshot, intents_snapshot=None):
        """Фоновый воркер сохранения. force_all=True — сессия всегда сохраняет ВСЮ
        структуру целиком, независимо от фильтра «Выросшие/Упавшие» на экране в
        момент сохранения: иначе легко случайно сохранить как сессию только часть
        данных и потерять остальное."""
        try:
            out, _ = self._export_dataframe(force_all=True, source=snapshot,
                                            intents=intents_snapshot)
            if out.empty:
                self.after(0, lambda: self._on_session_save_error("Нет данных для сохранения."))
                return

            out.to_csv(csv_path, index=False, encoding="utf-8-sig", sep=";", decimal=",")

            json_path = os.path.splitext(csv_path)[0] + ".session.json"
            meta = {
                "app_version": VERSION,
                "saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
                "rows": int(len(out)),
                "mau_coef": self.mau_coef,
                "show_mau": bool(self.show_mau),
                "selected_base_col": self.selected_base_col,
                "selected_target_col": self.selected_target_col,
            }
            try:
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False, indent=2)
            except Exception as e:
                # Не критично: сама структура уже сохранена в CSV, настройки — бонус
                G.log(f"  [!] Не удалось сохранить настройки сессии (.session.json): {e}")

            self.after(0, lambda: self._on_session_save_success(csv_path, len(out)))
        except Exception as e:
            import traceback
            err_details = f"{e}\n\n{traceback.format_exc()}"
            self.after(0, lambda: self._on_session_save_error(err_details))

    def _on_session_save_success(self, path, row_count):
        self._set_session_ui_state(busy=False)
        self.set_status_text(f"Сессия сохранена: {os.path.basename(path)} ({row_count:,} строк)".replace(",", " "))
        messagebox.showinfo("Готово", f"Сессия сохранена в файл:\n{path}\n\n"
                            "Чтобы продолжить работу позже без повторной кластеризации — "
                            "«📂 Загрузить сессию».")

    def _on_session_save_error(self, err_msg):
        self._set_session_ui_state(busy=False)
        self.set_status_text("Ошибка при сохранении сессии.")
        messagebox.showerror("Ошибка сохранения сессии", f"Не удалось сохранить сессию:\n{err_msg}")

    def load_session(self):
        if (self.is_exporting or self.is_session_io or self.is_clustering
                or getattr(self, "is_computing_markers", False)):
            messagebox.showinfo("Сессия", "Дождитесь завершения текущей операции.")
            return

        path = filedialog.askopenfilename(
            filetypes=[("Сессия кластеризации (CSV)", "*.csv"), ("Все файлы", "*.*")],
            initialdir=USER_DIR
        )
        if not path:
            return

        if self.struct and not messagebox.askyesno(
                "Загрузка сессии",
                "Текущая структура рубрик будет заменена содержимым файла.\n"
                "Несохранённые правки потеряются. Продолжить?"):
            return

        self._set_session_ui_state(busy=True, action="load")
        self.set_status_text("⏳ Загрузка сессии... Пожалуйста, подождите.")

        threading.Thread(
            target=self._run_async_load_session,
            args=(path,),
            daemon=True
        ).start()

    def _run_async_load_session(self, csv_path):
        try:
            df = None
            for enc in ("utf-8-sig", "cp1251"):
                try:
                    df = pd.read_csv(csv_path, sep=";", decimal=",", encoding=enc)
                    break
                except UnicodeDecodeError:
                    continue
            if df is None:
                self.after(0, lambda: self._on_session_load_error(
                    "Не удалось прочитать файл ни в UTF-8, ни в Windows-1251."))
                return

            required = {"Запрос", "Основная рубрика", "Подрубрика",
                       "ID рубрики", "ID подрубрики", "Пример подрубрики"}
            missing = required - set(df.columns)
            if missing:
                self.after(0, lambda: self._on_session_load_error(
                    "Это не похоже на файл сессии или экспорта: не хватает колонок "
                    f"{', '.join(sorted(missing))}."))
                return

            # Колонки поисковых консолей и вычисленную «Динамику» убираем ДО
            # построения структуры: иначе позиции/показы Яндекса ошибочно попали бы
            # в metric_cols как ещё один период трафика (а MAU от позиции в выдаче
            # — бессмыслица). Если данные консолей снова нужны — «📈 Позиции»
            # подтянет их заново из кэша за секунды, тут ничего не теряется навсегда.
            drop_cols = [c for c in df.columns
                        if c in SC.SC_COLS or str(c).startswith("Динамика")]
            clean_df = df.drop(columns=drop_cols) if drop_cols else df

            json_path = os.path.splitext(csv_path)[0] + ".session.json"
            meta = {}
            if os.path.exists(json_path):
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        meta = json.load(f) or {}
                except Exception as e:
                    G.log(f"  [!] Не удалось прочитать настройки сессии (.session.json): {e}")

            # Сборку структуры (groupby+сортировка) тоже считаем здесь, в
            # фоновом потоке, а не в _on_session_load_success на главном —
            # раньше именно этот расчёт (не сам файл-ввод, он и так был
            # фоновым) вешал интерфейс на секунды-десятки секунд на больших
            # сессиях, и Windows показывал «Не отвечает».
            struct_data = self._compute_struct_data(clean_df)

            self.after(0, lambda: self._on_session_load_success(clean_df, meta, len(df), struct_data))
        except Exception as e:
            import traceback
            err_details = f"{e}\n\n{traceback.format_exc()}"
            self.after(0, lambda: self._on_session_load_error(err_details))

    def _on_session_load_success(self, df, meta, row_count, struct_data=None):
        self._set_session_ui_state(busy=False)
        try:
            # Настройки — ДО build_struct()/build_struct_from_precomputed():
            # внутри них вызываются _update_period_combos() и
            # _apply_tree_columns(), которые должны увидеть уже
            # восстановленные значения, а не только что созданные.
            base_col = meta.get("selected_base_col")
            target_col = meta.get("selected_target_col")
            self.selected_base_col = base_col if isinstance(base_col, str) else None
            self.selected_target_col = target_col if isinstance(target_col, str) else None

            coef = meta.get("mau_coef")
            if isinstance(coef, (int, float)) and coef > 0:
                self.mau_coef = float(coef)
                self.entry_mau_coef.delete(0, "end")
                self.entry_mau_coef.insert(0, str(self.mau_coef))

            self.show_mau = bool(meta.get("show_mau", False))
            if self.show_mau:
                self.cb_show_mau.select()
            else:
                self.cb_show_mau.deselect()

            if struct_data is not None:
                self.build_struct_from_precomputed(struct_data)
            else:
                self.build_struct(df)

            # build_struct не восстанавливает self.intents_map (её заполняет только
            # ИИ-разметка) — берём из колонки «Интент», если она есть в файле
            if "Интент" in df.columns:
                self.intents_map = {q: str(v) for q, v in zip(df["Запрос"], df["Интент"])
                                    if isinstance(v, str) and v not in ("", "-")}
            else:
                self.intents_map = {}

            self.populate_tree()
            self.tabview.set("2. Результаты и экспорт 📊")

            saved_at = meta.get("saved_at")
            when = f" (сохранена {saved_at})" if saved_at else ""
            self.set_status_text(f"Сессия загружена: {row_count:,} строк{when}.".replace(",", " "))
            note = ("" if meta else "\n\nНастройки (MAU, периоды) не найдены рядом — это обычный "
                                    "экспорт, а не сохранённая сессия, использованы значения по умолчанию.")
            messagebox.showinfo("Готово", f"Сессия загружена: {row_count:,} строк.{note}".replace(",", " "))
        except Exception as e:
            import traceback
            self._on_session_load_error(f"{e}\n\n{traceback.format_exc()}")

    def _on_session_load_error(self, err_msg):
        self._set_session_ui_state(busy=False)
        self.set_status_text("Ошибка при загрузке сессии.")
        messagebox.showerror("Ошибка загрузки сессии", f"Не удалось загрузить сессию:\n{err_msg}")

    def _set_session_ui_state(self, busy=True, action=None):
        self.is_session_io = busy
        if busy:
            if hasattr(self, "btn_save_session"):
                self.btn_save_session.configure(
                    state="disabled",
                    text="⏳ Сохранение..." if action == "save" else "💾 Сохранить сессию")
            if hasattr(self, "btn_load_session"):
                self.btn_load_session.configure(
                    state="disabled",
                    text="⏳ Загрузка..." if action == "load" else "📂 Загрузить сессию")
        else:
            if hasattr(self, "btn_save_session"):
                self.btn_save_session.configure(state="normal", text="💾 Сохранить сессию")
            if hasattr(self, "btn_load_session"):
                self.btn_load_session.configure(state="normal", text="📂 Загрузить сессию")

    # =================================================================
    #  ИНДЕКСАЦИЯ ПО БАЗЕ ВЕБМАСТЕРА
    # =================================================================
    #
    # Пользователь указывает СКАЧАННУЮ базу Вебмастера как есть — файл на
    # десятки ГБ. Чтение и разбор берёт на себя модуль webmaster_index.py:
    # потоково (построчно, без загрузки в память целиком), с прогрессом и
    # отменой, а разобранный результат кладёт в кэш в папке wm_cache рядом
    # с программой — второй запуск занимает секунды. Если базу перекачали,
    # кэш пересобирается сам.
    #
    # Разобранная база живёт в памяти (self.webmaster_index) и
    # подмешивается в СЛЕДУЮЩИЙ экспорт автоматически — на саму
    # кластеризацию не влияет никак.
    #
    # Путь к базе и дата отсечки запоминаются в webmaster_index_config.json
    # рядом с программой (WEBMASTER_CONFIG_FILE) — никаких скрытых папок на
    # диске C, как и с остальными настройками.

    @staticmethod
    def _normalize_wm_url(u):
        """Нормализация адреса — одна на всю программу, живёт в
        webmaster_index.py. Раньше правило было продублировано здесь и в
        отдельном скрипте: два одинаковых куска кода, которые нужно помнить
        править вместе, — самый надёжный способ однажды получить «ничего не
        нашлось в базе» без единой ошибки в логах."""
        return WM.normalize_url(u)

    def _load_webmaster_config(self):
        if os.path.exists(WEBMASTER_CONFIG_FILE):
            try:
                with open(WEBMASTER_CONFIG_FILE, "r", encoding="utf-8") as f:
                    return json.load(f) or {}
            except Exception:
                pass
        return {}

    def _save_webmaster_config(self, path, cutoff_date):
        try:
            with open(WEBMASTER_CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump({"index_path": path, "cutoff_date": cutoff_date.isoformat()},
                          f, ensure_ascii=False, indent=2)
        except Exception as e:
            G.log(f"  [!] Не удалось сохранить настройки индексации: {e}")

    def _update_webmaster_status_label(self):
        if not hasattr(self, "lbl_webmaster_status"):
            return
        if not self.webmaster_index:
            self.lbl_webmaster_status.configure(text="База Вебмастера: не загружена",
                                                text_color="#888888")
            return
        meta = self.webmaster_index_meta
        cutoff_str = self.webmaster_cutoff_date.strftime("%d.%m.%Y") if self.webmaster_cutoff_date else "-"
        self.lbl_webmaster_status.configure(
            text=f"База Вебмастера: {meta.get('rows', 0):,} адресов, отсечка {cutoff_str}".replace(",", " "),
            text_color="#28a745")

    # =================================================================
    #  МАРКЕРЫ ТЕМАТИК (однословники по названиям — см. G.compute_topic_markers)
    # =================================================================
    #
    # Сам расчёт — в group_queries.py (чистая функция, без интерфейса). Здесь
    # только: собрать вход из ПОЛНОЙ структуры (точность считается по всей
    # базе, поэтому фильтр тренда слева сознательно не учитывается), запустить
    # в фоне по снимку структуры (как экспорт), показать и сохранить результат.
    # Результат кэшируется вместе с «отпечатком» структуры: если после расчёта
    # дерево правили (перенос, объединение, новая кластеризация), окно это
    # видит и пересчитывает, а не показывает молча устаревшие цифры.

    @staticmethod
    def _markers_fingerprint(struct):
        """Отпечаток структуры: рубрика, подрубрика и число запросов в ней.
        Меняется при переносе, объединении, переименовании и пересборке."""
        return tuple((rub, sub, len(qs)) for rub, subs in struct.items()
                     for sub, qs in subs.items())

    def _markers_is_fresh(self):
        res = getattr(self, "markers_result", None)
        return bool(res) and res.get("fingerprint") == self._markers_fingerprint(self.struct)

    def _markers_input(self, snapshot):
        """Вход движка — одна строка на видео, как в выгрузке (у одноимённых
        видео свои строки). Можно звать из фонового потока: работает по
        снимку структуры, живые поля интерфейса не читает."""
        out, _ = self._export_dataframe(force_all=True, source=snapshot, intents={})
        if out is None or out.empty or "Запрос" not in out.columns:
            return None
        cols = list(getattr(self, "metric_cols", None) or [])
        _, last_idx = self._get_period_indices()
        weight_col = None
        if last_idx is not None and last_idx < len(cols):
            weight_col = cols[last_idx]          # целевой период, как в дереве
        elif cols:
            weight_col = G.find_total_col(cols) or cols[-1]
        if weight_col not in out.columns:
            weight_col = None
        return (out["Запрос"].tolist(), out["Основная рубрика"].tolist(),
                out["Подрубрика"].tolist(),
                out[weight_col].tolist() if weight_col else None, weight_col)

    # v1.19.0: пороги окна маркеров (по умолчанию: отсечка по столбцу «Видео» —
    # до 100, до 100 маркеров рубрики и до 100 подтем). Одни и те же числа
    # действуют на рубрики и на подрубрики.
    MARKERS_DEFAULTS = {"min_df": 100, "top_n": 100, "subtopic_max": 100}
    MARKERS_LIMITS = {"min_df": (1, 1_000_000), "top_n": (1, 5000), "subtopic_max": (0, 5000)}

    @classmethod
    def _markers_settings_from(cls, raw):
        """Проверяет числа из строки настроек окна маркеров.
        raw — {"min_df": текст, "top_n": текст, "subtopic_max": текст}.
        Возвращает (settings, None) или (None, текст ошибки для пользователя)."""
        names = {"min_df": "«Мин. видео со словом»", "top_n": "«Маркеров на тему, до»",
                 "subtopic_max": "«Маркеров подтем, до»"}
        out = {}
        for k in ("min_df", "top_n", "subtopic_max"):
            txt = str(raw.get(k, cls.MARKERS_DEFAULTS[k])).strip().replace(" ", "").replace("\u00a0", "")
            lo, hi = cls.MARKERS_LIMITS[k]
            try:
                v = int(txt)
            except ValueError:
                return None, f"В поле {names[k]} должно быть целое число (сейчас: «{raw.get(k)}»)."
            if not lo <= v <= hi:
                return None, f"В поле {names[k]} допустимо от {lo} до {hi:,}".replace(",", " ") + f" (сейчас {v})."
            out[k] = v
        return out, None

    def _markers_saved_settings(self):
        """Пороги окна маркеров из файла настроек (или значения по умолчанию)."""
        cfg = getattr(self, "sc_config", None) or {}
        raw = {k: cfg.get(f"markers_{k}", v) for k, v in self.MARKERS_DEFAULTS.items()}
        st, err = self._markers_settings_from(raw)
        return st if st else dict(self.MARKERS_DEFAULTS)

    def _markers_save_settings(self, st):
        """Запоминает пороги в том же файле настроек программы (рядом с ней)."""
        try:
            cfg = dict(getattr(self, "sc_config", None) or SC.load_config())
            for k, v in st.items():
                cfg[f"markers_{k}"] = int(v)
            self.sc_config = cfg
            SC.save_config(cfg)
        except Exception:
            pass

    @staticmethod
    def _markers_params_text(params):
        """Подпись «с какими порогами посчитано» — для строки статуса окна."""
        if not params:
            return ""
        if params.get("min_df") is None:
            thr = "порог 0,5 % темы"
        else:
            thr = f"мин. {params['min_df']:,} видео со словом".replace(",", " ")
        return (f"Пороги: {thr}; до {params['top_n']} маркеров на рубрику/подрубрику "
                f"и до {params['subtopic_max']} подтем.")

    def _run_async_markers(self, snapshot, top_n, on_progress, on_done):
        """Фоновый воркер расчёта маркеров. on_progress/on_done вызываются в
        главном потоке через self.after.

        top_n — словарь порогов окна (v1.19.0: {"min_df", "top_n", "subtopic_max"})
        либо, как раньше, просто число маркеров рубрики (старые пороги)."""
        t0 = time.time()
        try:
            inp = self._markers_input(snapshot)
            if inp is None:
                self.after(0, lambda: on_done("Нет данных для расчёта.", None))
                return
            texts, rubs, subs, weights, wcol = inp
            if isinstance(top_n, dict):
                kw = {"top_n": top_n["top_n"], "sub_top_n": top_n["top_n"],
                      "subtopic_max": top_n["subtopic_max"], "min_df": top_n["min_df"]}
            else:
                kw = {"top_n": top_n}
            res = G.compute_topic_markers(
                texts, rubs, subs, weights=weights, weight_label=wcol,
                progress_cb=lambda m: self.after(0, lambda m=m: on_progress(m)), **kw)
            res["fingerprint"] = self._markers_fingerprint(snapshot)
            res["seconds"] = time.time() - t0
            res["computed_at"] = datetime.datetime.now()
            res["top_n"] = top_n
            self.after(0, lambda: on_done(None, res))
        except Exception as e:
            import traceback
            err = f"{e}\n\n{traceback.format_exc()}"
            self.after(0, lambda: on_done(err, None))

    @staticmethod
    def _fmt_pct(v):
        if v is None or (isinstance(v, float) and v != v):
            return ""
        return f"{v:.1f}".replace(".", ",")

    def _markers_rows_for(self, res, rub, sub=None):
        """Строки таблицы окна для рубрики (sub=None) или подрубрики и подпись
        под таблицей. Отдельно от виджетов — чтобы проверялось тестом."""
        if not res:
            return [], ""
        fmt_n = lambda n: f"{int(n):,}".replace(",", " ")
        if sub is None:
            df = res.get("rubrics")
            if df is None or df.empty:
                return [], f"По рубрике «{rub}» маркеров не нашлось."
            part = df[df["Рубрика"] == rub]
            if part.empty:
                return [], f"По рубрике «{rub}» маркеров не нашлось (слишком мало видео или слов)."
            # v1.19.1: сквозной номер (маркеры подтем продолжают нумерацию рубрики);
            # у файлов/результатов старых версий колонки нет — берём «Место»
            num_col = "№ в списке рубрики" if "№ в списке рубрики" in part.columns else "Место"
            rows = [(int(r[num_col]), r["Маркер"],
                     "рубрики" if r["Тип"] == G.MARKER_TYPE_RUBRIC else "подтемы",
                     fmt_n(r["Видео со словом"]), self._fmt_pct(r["Покрытие, %"]),
                     self._fmt_pct(r["Точность, %"]), self._fmt_pct(r["Охват набором, %"]),
                     r["Главная подрубрика"], r["Формы слова"])
                    for _, r in part.iterrows()]
            gen = part[part["Тип"] == G.MARKER_TYPE_RUBRIC]
            total = int(part["Видео в рубрике"].iloc[0])
            text = f"Рубрика «{rub}»: {fmt_n(total)} видео."
            if len(gen):
                text += (f" Первые {len(gen)} маркеров рубрики вместе покрывают "
                         f"{self._fmt_pct(gen['Охват набором, %'].iloc[-1])} % её видео.")
            n_sub = int((part["Тип"] == G.MARKER_TYPE_SUBTOPIC).sum())
            if n_sub:
                text += (f" Ниже — {n_sub} маркер(ов) подтем: точные, но живут в одной подрубрике."
                         f" Всего в списке {len(part)}: маркеры рубрики № 1–{len(gen)}, "
                         f"маркеры подтем № {len(gen) + 1}–{len(part)}.")
            return rows, text
        df = res.get("subrubrics")
        if df is None or df.empty:
            return [], f"По подрубрике «{sub}» маркеров не нашлось."
        part = df[(df["Рубрика"] == rub) & (df["Подрубрика"] == sub)]
        if part.empty:
            return [], f"По подрубрике «{sub}» маркеров не нашлось (слишком мало видео или слов)."
        rows = [(int(r["Место"]), r["Маркер"], "", fmt_n(r["Видео со словом"]),
                 self._fmt_pct(r["Покрытие, %"]), self._fmt_pct(r["Точность, %"]),
                 self._fmt_pct(r["Охват набором, %"]), "", r["Формы слова"])
                for _, r in part.iterrows()]
        total = int(part["Видео в подрубрике"].iloc[0])
        text = (f"Подрубрика «{sub}» ({rub}): {fmt_n(total)} видео. Первые {len(part)} маркеров "
                f"вместе покрывают {self._fmt_pct(part['Охват набором, %'].iloc[-1])} % её видео.")
        return rows, text

    @staticmethod
    def _markers_sort_rows(rows, idx, reverse):
        """Сортировка строк таблицы окна по столбцу idx (None — как пришли, то есть
        по силе). Числа «7 202», «32,0» сравниваются как числа, пустые — в конец."""
        if idx is None:
            return list(rows)

        def num(v):
            t = str(v).replace("\u00a0", "").replace(" ", "").replace(",", ".")
            try:
                return float(t)
            except ValueError:
                return None

        vals = [num(r[idx]) for r in rows]
        numeric = any(v is not None for v in vals) and all(
            v is not None or str(r[idx]).strip() == "" for v, r in zip(vals, rows))
        if numeric:
            full = [r for r, v in zip(rows, vals) if v is not None]
            empty = [r for r, v in zip(rows, vals) if v is None]
            full.sort(key=lambda r: num(r[idx]), reverse=reverse)
            return full + empty
        return sorted(rows, key=lambda r: str(r[idx]).lower(), reverse=reverse)

    @staticmethod
    def _markers_morph_note(res):
        """Подпись про режим склейки словоформ. Без pymorphy3 — точная команда
        установки прямо в окне: пользователь сразу видит, чего не хватает."""
        if not res:
            return ""
        if res.get("morph") == "pymorphy3":
            return "Словоформы: pymorphy3."
        return ("Словоформы склеены упрощённо (pymorphy3 не найден) — для точной склейки: "
                "pip install pymorphy3 pymorphy3-dicts-ru")

    def _markers_sheets(self, res):
        """Листы файла маркеров: по рубрикам, по подрубрикам и пояснения."""
        sheets = []
        if res.get("rubrics") is not None and len(res["rubrics"]):
            sheets.append(("Маркеры рубрик", res["rubrics"]))
        if res.get("subrubrics") is not None and len(res["subrubrics"]):
            sheets.append(("Маркеры подрубрик", res["subrubrics"]))
        sheets.append(("Как читать", G.topic_markers_help_df(res.get("morph"), res.get("params"))))
        return sheets

    def open_topic_markers_window(self):
        win_old = getattr(self, "_markers_win", None)
        if win_old is not None:
            try:
                if win_old.winfo_exists():
                    win_old.deiconify()
                    win_old.lift()
                    win_old.focus_force()
                    return
            except Exception:
                pass
        if not self.struct:
            messagebox.showwarning("Маркеры тематик",
                                   "Сначала выполните кластеризацию или загрузите сессию.")
            return

        win = ctk.CTkToplevel(self)
        self._apply_window_icon(win)
        win.title("Маркеры тематик — однословники по названиям видео")
        win.geometry("1320x680")
        win.transient(self)
        self._markers_win = win
        state = {"alive": True, "sel": None}   # sel = (рубрика, подрубрика|None)

        def _alive():
            if not state["alive"]:
                return False
            try:
                return bool(win.winfo_exists())
            except Exception:
                return False

        ctk.CTkLabel(
            win, justify="left", anchor="w", wraplength=1280, text_color="#aaaaaa",
            text=("Слова из названий видео, по которым тему можно найти в базе. Порядок — по силе "
                  "маркера: покрытие (какая доля видео темы содержит слово) × точность (какая доля "
                  "всех видео базы с этим словом — из этой темы). «Охват» — сколько видео темы "
                  "содержат хотя бы одно слово с 1-го по текущее место. Маркеры подтем — слова, "
                  "живущие почти целиком в одной подрубрике (как «роблокс» в играх). Считается по "
                  "ВСЕЙ базе, фильтр тренда слева не учитывается. Пороги ниже действуют и на рубрики, "
                  "и на подрубрики; после изменения нажмите «Пересчитать». Клик по заголовку "
                  "столбца сортирует таблицу (клик по «№» — обратно по силе).")
        ).pack(fill="x", padx=14, pady=(12, 6))

        set_row = ctk.CTkFrame(win, fg_color="transparent")
        set_row.pack(fill="x", padx=14, pady=(0, 6))
        saved = self._markers_saved_settings()
        set_entries = {}
        for key, label, tip in (
                ("min_df", "Мин. видео со словом:",
                 "Слово попадает в список, только если оно есть минимум в стольких видео темы "
                 "(столбец «Видео»). Одинаково для рубрик и подрубрик."),
                ("top_n", "Маркеров на тему, до:",
                 "Сколько маркеров показывать на рубрику (общих) и на подрубрику — лучшие по силе "
                 "среди прошедших порог. Если прошедших меньше — показываются все."),
                ("subtopic_max", "Маркеров подтем, до:",
                 "Сколько маркеров подтем (слов, живущих в одной подрубрике) показывать на рубрику "
                 "отдельным блоком под общими маркерами.")):
            ctk.CTkLabel(set_row, text=label).pack(side="left", padx=(0, 4))
            ent = ctk.CTkEntry(set_row, width=80)
            ent.insert(0, str(saved[key]))
            ent.pack(side="left", padx=(0, 14))
            CTkToolTip(ent, tip)
            set_entries[key] = ent

        def read_settings():
            return self._markers_settings_from({k: e.get() for k, e in set_entries.items()})

        top_row = ctk.CTkFrame(win, fg_color="transparent")
        top_row.pack(fill="x", padx=14)
        btn_recalc = ctk.CTkButton(top_row, text="🔄 Пересчитать", width=140, height=30,
                                   fg_color="#495057", hover_color="#343a40")
        btn_recalc.pack(side="left")
        lbl_status = ctk.CTkLabel(top_row, text="", text_color="#888888", anchor="w",
                                  justify="left", wraplength=1100)
        lbl_status.pack(side="left", padx=(10, 0), fill="x", expand=True)

        split = ctk.CTkFrame(win, fg_color="transparent")
        split.pack(fill="both", expand=True, padx=14, pady=8)
        split.grid_columnconfigure(0, weight=1, uniform="mk")
        split.grid_columnconfigure(1, weight=4, uniform="mk")
        split.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(split, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        nav_bar = ttk.Scrollbar(left, orient="vertical")
        nav = ttk.Treeview(left, style="Dark.Treeview", show="tree", selectmode="browse",
                           yscrollcommand=nav_bar.set)
        nav_bar.config(command=nav.yview)
        nav_bar.pack(side="right", fill="y")
        nav.pack(side="left", fill="both", expand=True)

        right = ctk.CTkFrame(split, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        cols = ("place", "word", "type", "videos", "cov", "prec", "cum", "main_sub", "forms")
        heads = {"place": ("№", 40), "word": ("Маркер", 130), "type": ("Тип", 80),
                 "videos": ("Видео", 85), "cov": ("Покрытие, %", 115), "prec": ("Точность, %", 115),
                 "cum": ("Охват, %", 90), "main_sub": ("Главная подрубрика", 170),
                 "forms": ("Формы слова", 210)}
        tbl_bar = ttk.Scrollbar(right, orient="vertical")
        tbl = ttk.Treeview(right, style="Dark.Treeview", columns=cols, show="headings",
                           selectmode="extended", yscrollcommand=tbl_bar.set)
        tbl_bar.config(command=tbl.yview)
        sort_state = {"col": None, "rev": False}

        def sort_by(col):
            if sort_state["col"] == col:
                sort_state["rev"] = not sort_state["rev"]
            else:
                sort_state["col"] = col
                # числа — сначала большие, текст — по алфавиту, «№» — по месту
                sort_state["rev"] = col in ("videos", "cov", "prec", "cum")
            if col == "place":
                sort_state["col"] = None
                sort_state["rev"] = False
            show_selection()

        for c in cols:
            title, width = heads[c]
            tbl.heading(c, text=title, command=lambda c=c: sort_by(c))
            tbl.column(c, width=width, anchor="w" if c in ("word", "main_sub", "forms", "type") else "e",
                       stretch=c in ("forms", "main_sub"))
        tbl.tag_configure("subtopic", foreground="#9aa0a6")
        tbl_bar.pack(side="right", fill="y")
        tbl.pack(side="left", fill="both", expand=True)

        lbl_summary = ctk.CTkLabel(win, text="", anchor="w", justify="left", wraplength=1280)
        lbl_summary.pack(fill="x", padx=14)

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(6, 12))
        nav_map = {}   # iid дерева -> (рубрика, подрубрика|None)

        def show_selection():
            if not _alive():
                return
            tbl.delete(*tbl.get_children())
            res = self.markers_result
            if not res or not state["sel"]:
                lbl_summary.configure(text="")
                return
            rub, sub = state["sel"]
            rows, text = self._markers_rows_for(res, rub, sub)
            rows = self._markers_sort_rows(rows, cols.index(sort_state["col"])
                                           if sort_state["col"] else None, sort_state["rev"])
            for c in cols:
                arrow = ""
                if sort_state["col"] == c:
                    arrow = " ▼" if sort_state["rev"] else " ▲"
                tbl.heading(c, text=heads[c][0] + arrow)
            for row in rows:
                tbl.insert("", "end", values=row,
                           tags=("subtopic",) if row[2] == "подтемы" else ())
            lbl_summary.configure(text=text)

        def fill_nav():
            if not _alive():
                return
            nav.delete(*nav.get_children())
            nav_map.clear()
            res = self.markers_result
            if not res:
                return
            frames = [df for df in (res.get("rubrics"), res.get("subrubrics")) if df is not None and len(df)]
            if not frames:
                return
            rub_order = list(dict.fromkeys(
                pd.concat([df["Рубрика"] for df in frames], ignore_index=True).tolist()))
            subs_df = res.get("subrubrics")
            want = state["sel"] or (getattr(self, "current_rub", None), getattr(self, "current_sub", None))
            to_select = None
            for rub in rub_order:
                rid = nav.insert("", "end", text=rub, open=False)
                nav_map[rid] = (rub, None)
                if want and want[0] == rub and want[1] is None:
                    to_select = rid
                if subs_df is not None and len(subs_df):
                    for sub in dict.fromkeys(subs_df.loc[subs_df["Рубрика"] == rub, "Подрубрика"]):
                        sid = nav.insert(rid, "end", text=sub)
                        nav_map[sid] = (rub, sub)
                        if want and want[0] == rub and want[1] == sub:
                            to_select = sid
                            nav.item(rid, open=True)
            if to_select is None and nav.get_children():
                to_select = nav.get_children()[0]
            if to_select:
                nav.selection_set(to_select)
                nav.see(to_select)
                state["sel"] = nav_map[to_select]
            show_selection()

        def on_nav_select(event=None):
            sel = nav.selection()
            if sel and sel[0] in nav_map:
                state["sel"] = nav_map[sel[0]]
                show_selection()
        nav.bind("<<TreeviewSelect>>", on_nav_select)

        def set_status():
            if not _alive():
                return
            res = self.markers_result
            if self.is_computing_markers:
                return
            if not res:
                lbl_status.configure(text="Ещё не посчитано.", text_color="#888888")
            elif not self._markers_is_fresh():
                lbl_status.configure(
                    text="⚠ Структура изменилась после расчёта — цифры устарели, нажмите «Пересчитать».",
                    text_color="#e0a800")
            else:
                cur, _err = read_settings()
                used = res.get("params") or {}
                changed = bool(cur) and any(used.get(k) != cur[k]
                                            for k in ("min_df", "top_n", "subtopic_max"))
                base = (f"Посчитано в {res['computed_at']:%H:%M} по {res['n_videos']:,} видео "
                        f"за {res['seconds']:.0f} с. ").replace(",", " ")
                if changed:
                    lbl_status.configure(
                        text=base + "⚠ Пороги в полях изменены — нажмите «Пересчитать». Сейчас на экране: "
                             + self._markers_params_text(used),
                        text_color="#e0a800")
                else:
                    lbl_status.configure(
                        text=base + self._markers_params_text(used) + " " + self._markers_morph_note(res),
                        text_color="#28a745" if res.get("morph") == "pymorphy3" else "#e0a800")

        def on_progress(msg):
            if _alive():
                lbl_status.configure(text=f"⏳ {msg}", text_color="#17a2b8")

        def on_done(err, res):
            self.is_computing_markers = False
            if res is not None:
                self.markers_result = res
            if not _alive():
                return
            btn_recalc.configure(state="normal", text="🔄 Пересчитать")
            if err:
                lbl_status.configure(text="Ошибка расчёта маркеров.", text_color="#dc3545")
                messagebox.showerror("Маркеры тематик", f"Не удалось посчитать маркеры:\n{err[:1500]}",
                                     parent=win)
                return
            set_status()
            fill_nav()

        def start():
            if self.is_computing_markers:
                return
            if self.is_clustering or self.is_session_io or getattr(self, "is_loading_files", False):
                # v1.17.4: обратная блокировка (start_clustering и load_session
                # уже не стартуют во время расчёта маркеров). Иначе кластеризация
                # подменила бы source_out/metric_cols посреди чтения маркерами.
                messagebox.showinfo("Маркеры тематик",
                                    "Сейчас идёт кластеризация, загрузка сессии или чтение файлов. "
                                    "Дождитесь окончания и нажмите «Пересчитать».", parent=win)
                return
            if not self.struct:
                messagebox.showwarning("Маркеры тематик", "Нет структуры для расчёта.", parent=win)
                return
            st, err = read_settings()
            if err:
                messagebox.showwarning("Маркеры тематик", err, parent=win)
                return
            self._markers_save_settings(st)
            self.is_computing_markers = True
            btn_recalc.configure(state="disabled", text="⏳ Считаю...")
            lbl_status.configure(text="⏳ Готовлю данные... (на 2 млн видео — около минуты)",
                                 text_color="#17a2b8")
            threading.Thread(target=self._run_async_markers,
                             args=(self._snapshot_struct(), st, on_progress, on_done),
                             daemon=True).start()
        btn_recalc.configure(command=start)
        for ent in set_entries.values():
            ent.bind("<Return>", lambda e: start())
            ent.bind("<KeyRelease>", lambda e: set_status())

        def rows_on_screen():
            return [tbl.item(i, "values") for i in tbl.get_children()]

        def copy_words():
            rows = rows_on_screen()
            if not rows:
                return
            self.clipboard_clear()
            self.clipboard_append("\n".join(str(r[1]) for r in rows))
            lbl_status.configure(text=f"📋 Скопировано слов: {len(rows)}", text_color="#28a745")

        def copy_table():
            rows = rows_on_screen()
            if not rows:
                return
            lines = ["\t".join(heads[c][0] for c in cols)]
            lines += ["\t".join(str(v) for v in r) for r in rows]
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
            lbl_status.configure(text=f"📋 Таблица скопирована ({len(rows)} строк) — вставляется в Excel.",
                                 text_color="#28a745")

        def save_xlsx():
            res = self.markers_result
            if not res:
                messagebox.showinfo("Маркеры тематик", "Сначала дождитесь расчёта.", parent=win)
                return
            path = filedialog.asksaveasfilename(
                parent=win, defaultextension=".xlsx",
                filetypes=[("Excel", "*.xlsx")],
                initialfile="маркеры_тематик.xlsx", initialdir=USER_DIR)
            if not path:
                return
            try:
                G._write_xlsx_streaming(path, self._markers_sheets(res))
            except Exception as e:
                messagebox.showerror("Маркеры тематик", f"Не удалось сохранить файл:\n{e}", parent=win)
                return
            note = "" if self._markers_is_fresh() else (
                "\n\nВнимание: структура менялась после расчёта — в файле цифры на момент расчёта.")
            messagebox.showinfo("Маркеры тематик", f"Сохранено:\n{path}{note}", parent=win)

        ctk.CTkButton(btn_row, text="📋 Копировать слова", width=160, command=copy_words,
                      fg_color="#495057", hover_color="#343a40").pack(side="left")
        ctk.CTkButton(btn_row, text="📋 Копировать таблицу", width=170, command=copy_table,
                      fg_color="#495057", hover_color="#343a40").pack(side="left", padx=6)
        ctk.CTkButton(btn_row, text="💾 Сохранить в XLSX (все рубрики)", width=240, command=save_xlsx,
                      fg_color="#28a745", hover_color="#218838").pack(side="right")

        def on_close():
            state["alive"] = False
            self._markers_win = None
            try:
                win.destroy()
            except Exception:
                pass
        win.protocol("WM_DELETE_WINDOW", on_close)

        if self.markers_result:
            fill_nav()
        if self.is_computing_markers:
            # расчёт, запущенный из прошлого окна, ещё идёт — его колбэки
            # привязаны к закрытому окну, новое просто подождёт и покажет итог
            btn_recalc.configure(state="disabled", text="⏳ Считаю...")
            lbl_status.configure(text="⏳ Расчёт, запущенный ранее, ещё идёт...", text_color="#17a2b8")

            def _wait():
                if not _alive():
                    return
                if self.is_computing_markers:
                    win.after(1000, _wait)
                else:
                    btn_recalc.configure(state="normal", text="🔄 Пересчитать")
                    set_status()
                    fill_nav()
            win.after(1000, _wait)
        elif not self._markers_is_fresh():
            start()
        else:
            set_status()

    def open_webmaster_index_modal(self):
        """Окно проверки индексации.

        Указывается СКАЧАННАЯ база Вебмастера как есть — программа читает её
        сама, ничего готовить заранее не нужно. Первый проход по файлу на
        десятки гигабайт идёт несколько минут (с прогрессом и кнопкой
        «Отмена»), результат складывается в кэш рядом с программой, и все
        следующие запуски — это секунды. Если базу перекачали, кэш
        обновляется сам.
        """
        cfg = self._load_webmaster_config()
        default_date = None
        if cfg.get("cutoff_date"):
            try:
                default_date = datetime.date.fromisoformat(cfg["cutoff_date"])
            except ValueError:
                default_date = None
        if default_date is None:
            default_date = self.webmaster_cutoff_date or datetime.date(datetime.date.today().year, 7, 1)

        win = ctk.CTkToplevel(self)
        self._apply_window_icon(win)
        win.title("Индексация по базе Яндекс.Вебмастера")
        win.geometry("640x400")
        win.transient(self)
        win.grab_set()

        ctk.CTkLabel(win, text="Файл базы Вебмастера («Все страницы сайта, известные Вебмастеру»):",
                    anchor="w").pack(fill="x", padx=14, pady=(14, 2))
        path_row = ctk.CTkFrame(win, fg_color="transparent")
        path_row.pack(fill="x", padx=14)
        path_var = tk.StringVar(value=cfg.get("index_path", ""))
        ctk.CTkEntry(path_row, textvariable=path_var, width=450).pack(side="left", padx=(0, 6))

        def browse():
            start_dir = os.path.dirname(path_var.get()) if path_var.get() else USER_DIR
            p = filedialog.askopenfilename(
                filetypes=[("Выгрузка Вебмастера (CSV)", "*.csv"), ("Все файлы", "*.*")],
                initialdir=start_dir or USER_DIR
            )
            if p:
                path_var.set(p)
        ctk.CTkButton(path_row, text="Обзор...", width=80, command=browse).pack(side="left")

        ctk.CTkLabel(win, text="Указывайте скачанный файл как есть — программа разберёт его сама. "
                               "Первый раз это несколько минут, дальше — секунды.",
                    text_color="#888888", justify="left", anchor="w",
                    wraplength=600).pack(fill="x", padx=14, pady=(4, 0))

        ctk.CTkLabel(win, text="Дата отсечки («видел ли робот страницу после этой даты»):",
                    anchor="w").pack(fill="x", padx=14, pady=(12, 2))
        date_row = ctk.CTkFrame(win, fg_color="transparent")
        date_row.pack(fill="x", padx=14)
        date_var = tk.StringVar(value=default_date.strftime("%d.%m.%Y"))
        ctk.CTkEntry(date_row, textvariable=date_var, width=120).pack(side="left", padx=(0, 6))

        def open_calendar():
            try:
                cur = datetime.datetime.strptime(date_var.get().strip(), "%d.%m.%Y").date()
            except ValueError:
                cur = default_date

            def on_pick(d):
                date_var.set(d.strftime("%d.%m.%Y"))
            SimpleCalendarPopup(win, cur, on_pick)
        ctk.CTkButton(date_row, text="🗓", width=40, command=open_calendar).pack(side="left")

        force_var = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(win, text="Перечитать базу заново (если она обновилась, а программа "
                                  "этого не заметила)",
                       variable=force_var).pack(anchor="w", padx=14, pady=(10, 6))

        progress = ctk.CTkProgressBar(win)
        progress.set(0)
        progress.pack(fill="x", padx=14, pady=(4, 4))

        lbl_result = ctk.CTkLabel(win, text="", text_color="#888888", wraplength=600, justify="left")
        lbl_result.pack(fill="x", padx=14)

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(pady=(8, 14))

        state = {"cancel": None, "alive": True}

        def _win_alive():
            """Окно могли закрыть крестиком посреди многоминутного чтения базы.
            Тогда все виджеты уже мертвы, и каждый тик прогресса летел бы
            TclError'ом в главный цикл Tk."""
            if not state["alive"]:
                return False
            try:
                return bool(win.winfo_exists())
            except Exception:
                return False

        def on_progress(done, total, rows, elapsed, phase="read"):
            if not _win_alive():
                return
            frac = (done / total) if total else 0.0
            progress.set(min(1.0, frac))
            eta = ""
            if frac > 0.01 and elapsed > 1:
                remain = elapsed / frac - elapsed
                eta = f", осталось ~{int(remain // 60)} мин" if remain >= 60 else f", осталось ~{int(remain)} с"
            if phase == "save":
                # Отдельная фаза после чтения: пишем разобранную базу в кэш.
                # На десятках миллионов адресов это тоже не пара секунд, и
                # без этой строки экран после «100%» молча замирал бы дальше.
                btn_run.configure(text="⏳ Сохраняю кэш...")
                lbl_result.configure(
                    text=f"Сохраняю кэш: {100 * frac:.1f}%  ({rows:,} адресов{eta})".replace(",", " "),
                    text_color="#888888")
            else:
                lbl_result.configure(
                    text=f"Читаю базу: {100 * frac:.1f}%  ({rows:,} строк{eta})".replace(",", " "),
                    text_color="#888888")

        def on_done(err, meta=None, source=None, cancelled=False):
            # Данные применяются в воркере ДО этого колбэка, поэтому закрытое
            # окно не теряет уже прочитанную базу — просто некуда рисовать
            if not _win_alive():
                return
            btn_run.configure(state="normal", text="Проверить индексацию")
            btn_cancel.configure(state="disabled")
            state["cancel"] = None
            if cancelled:
                progress.set(0)
                lbl_result.configure(text="Отменено.", text_color="#888888")
                return
            if err:
                progress.set(0)
                lbl_result.configure(text=f"Ошибка: {err}", text_color="#dc3545")
                return
            progress.set(1.0)
            src_txt = {"archive": "база прочитана целиком, кэш сохранён",
                      "cache": "взят готовый кэш",
                      "index": "прочитан готовый файл индекса"}.get(source, "")
            if source == "archive" and meta.get("cache_saved") is False:
                src_txt = (f"база прочитана целиком, но кэш НЕ сохранён: "
                           f"{meta.get('cache_error') or 'причина неизвестна'}; "
                           f"в следующий раз файл придётся читать заново")
            result_text = (f"Готово: {meta['rows']:,} адресов, из них {meta['searchable']:,} "
                          f"в поиске ({src_txt}).").replace(",", " ")
            lbl_result.configure(text=result_text, text_color="#28a745")
            self._save_webmaster_config(path_var.get().strip(), self.webmaster_cutoff_date)
            self._update_webmaster_status_label()
            # Раньше окно само тихо закрывалось через 2 секунды с тем же текстом
            # внутри себя — легко было не заметить и не понять, что делать
            # дальше (реальный случай: сверка прошла, а куда смотреть результат
            # по запросам — не очевидно). Теперь — окно, которое нужно закрыть
            # самому, с прямой инструкцией, а не автоматически исчезающая надпись.
            cutoff_str = (self.webmaster_cutoff_date.strftime("%d.%m.%Y")
                         if self.webmaster_cutoff_date else "?")
            messagebox.showinfo(
                "Индексация — готово",
                f"{result_text}\n\n"
                "Результат по каждому запросу и видео показывается не здесь, а в "
                "выгрузке. Чтобы его увидеть:\n\n"
                "1. Перейдите на вкладку «2. Результаты и экспорт».\n"
                "2. Нажмите «💾 ВЫГРУЗИТЬ РЕЗУЛЬТАТ (XLSX)» — именно XLSX, в CSV "
                "этих данных не будет.\n\n"
                f"В файле появятся колонки «Статус в Базе Я» / «Видел после {cutoff_str}» "
                "на листе «Запросы», а также два отдельных листа: «Индексация по URL» "
                "и «Индексация по рубрикам»."
            )
            if _win_alive():
                try:
                    win.destroy()
                except Exception:
                    pass

        def run_check():
            path = path_var.get().strip()
            if not path or not os.path.exists(path):
                messagebox.showwarning("Индексация", "Укажите существующий файл базы Вебмастера.")
                return
            try:
                cutoff = datetime.datetime.strptime(date_var.get().strip(), "%d.%m.%Y").date()
            except ValueError:
                messagebox.showwarning("Индексация", "Дата должна быть в формате ДД.ММ.ГГГГ.")
                return

            btn_run.configure(state="disabled", text="⏳ Читаю...")
            btn_cancel.configure(state="normal")
            progress.set(0)
            lbl_result.configure(text="Открываю файл...", text_color="#888888")

            cancel_event = threading.Event()
            state["cancel"] = cancel_event
            self.is_loading_wm = True      # сбрасывается в finally воркера, даже если окно уже закрыто
            threading.Thread(
                target=self._run_async_load_webmaster_index,
                args=(path, cutoff, on_progress, on_done, bool(force_var.get()), cancel_event),
                daemon=True
            ).start()

        def do_cancel():
            ev = state.get("cancel")
            if ev is not None:
                ev.set()
                btn_cancel.configure(state="disabled", text="Отменяю...")

        def on_close():
            """Закрытие окна крестиком = отмена чтения. Иначе поток продолжал
            бы вычитывать базу на десятки гигабайт в пустоту, нагружая диск."""
            state["alive"] = False
            ev = state.get("cancel")
            if ev is not None:
                ev.set()
            try:
                win.destroy()
            except Exception:
                pass
        win.protocol("WM_DELETE_WINDOW", on_close)

        btn_run = ctk.CTkButton(btn_row, text="Проверить индексацию", command=run_check, width=180)
        btn_run.pack(side="left", padx=(0, 8))
        btn_cancel = ctk.CTkButton(btn_row, text="Отмена", command=do_cancel, width=100,
                                   fg_color="#6c757d", hover_color="#5a6268", state="disabled")
        btn_cancel.pack(side="left")

    def _run_async_load_webmaster_index(self, path, cutoff_date, progress_cb, done_cb,
                                        force_rebuild=False, cancel_event=None):
        """Фоновый воркер: отдаёт файл модулю webmaster_index, который сам
        решает, читать сырую базу потоково или взять готовый кэш.

        Все обращения к виджетам идут через self.after — как и везде в
        программе, воркер сам ничего в интерфейсе не трогает. Прогресс
        прилетает часто, поэтому его дополнительно прореживаем по времени:
        иначе очередь Tk забивается сотнями обновлений в секунду и окно
        начинает подтормаживать сильнее, чем сам разбор файла."""
        last_ui = [0.0]

        def _progress(done, total, rows, elapsed, phase="read"):
            now = time.time()
            if now - last_ui[0] < 0.2:
                return
            last_ui[0] = now
            self.after(0, lambda: progress_cb(done, total, rows, elapsed, phase=phase))

        try:
            index, stats, source = WM.get_index(
                path, progress_cb=_progress, cancel_event=cancel_event,
                force_rebuild=force_rebuild)

            def apply():
                self.webmaster_index = index
                self.webmaster_cutoff_date = cutoff_date
                self.webmaster_index_meta = {
                    "path": path, "rows": stats["urls"], "searchable": stats["searchable"],
                    "source": source, "loaded_at": datetime.datetime.now(),
                    "cache_saved": stats.get("cache_saved", True),
                    "cache_error": stats.get("cache_error", ""),
                }
                done_cb(None, self.webmaster_index_meta, source)
            self.after(0, apply)
        except WM.CancelledError:
            self.after(0, lambda: done_cb(None, None, None, True))
        except Exception as e:
            err_text = str(e)
            G.log(f"  [!] Индексация: {err_text}")
            self.after(0, lambda: done_cb(err_text))
        finally:
            self.is_loading_wm = False

    @staticmethod
    def _find_row_url_col(df):
        """Колонка с адресом видео В САМОЙ df (если она там есть), по тем же
        именам, что и при первичном разборе файла в build_struct."""
        return next((c for c in df.columns
                    if str(c).strip().lower() in ("url", "ссылка", "link")), None)

    def _apply_webmaster_columns(self, out):
        """Добавляет к «Запросы» колонки «Статус в Базе Я» и «Видел после
        <дата>» по данным индекса Вебмастера. Ничего не делает и возвращает
        out как есть, если индекс не загружен — вызывать можно безусловно
        на каждом экспорте."""
        if not self.webmaster_index or "Запрос" not in out.columns:
            return out
        cutoff = self.webmaster_cutoff_date
        cutoff_str = cutoff.strftime("%d.%m.%Y") if cutoff else "?"
        # URL берём из СВОЕЙ колонки конкретной строки, если она есть в out:
        # у одинаковых по тексту "Запрос" строк (повтор названия видео у
        # разных роликов) self.query_url — словарь запрос->url — хранит
        # только ПОСЛЕДНИЙ встретившийся адрес и подставил бы его всем
        # одноимённым видео. Колонка в out — это url именно этой строки.
        url_col = self._find_row_url_col(out)
        url_series = out[url_col] if url_col is not None else None
        statuses, seen = [], []
        for i, q in enumerate(out["Запрос"]):
            url = url_series.iloc[i] if url_series is not None else self.query_url.get(q)
            norm = self._normalize_wm_url(url)
            rec = self.webmaster_index.get(norm) if norm else None
            if rec is None:
                statuses.append("Не найдено в Базе Я")
                seen.append("Неизвестно")
                continue
            statuses.append(rec["status"] or "-")
            la = rec.get("last_access")
            # "Видел после X" учитывает ТОЛЬКО живой индекс: если URL не
            # SEARCHABLE, визит робота для этого отчёта не считаем — иначе
            # «видел после X» может быть больше «проиндексировано», что выглядит
            # как ошибка (иначе число просмотренных роботом превышает число проиндексированных).
            if rec["status"] != "SEARCHABLE":
                seen.append("Нет")
            elif la and cutoff:
                seen.append("Да" if la >= cutoff else "Нет")
            else:
                seen.append("Неизвестно")
        out = out.copy()
        out["Статус в Базе Я"] = statuses
        out[f"Видел после {cutoff_str}"] = seen
        return out

    def _build_indexation_url_sheet(self, out):
        """Лист «Индексация по URL» — ОДНА строка на URL, не на запрос: у
        одного видео обычно несколько запросов, и если считать по строкам
        «Запросы», один и тот же URL посчитался бы несколько раз, а «Всего
        URL» на своде разъехалось бы с реальным числом залитых адресов."""
        if not self.webmaster_index or "Запрос" not in out.columns:
            return None
        keys = [c for c in ("ID рубрики", "Основная рубрика", "ID подрубрики", "Подрубрика")
               if c in out.columns]
        if not keys:
            return None

        work = out.copy()
        # НОРМАЛИЗОВАННЫЙ url как ключ группировки: иначе один и тот же
        # видео-адрес с разными query-параметрами у разных запросов
        # (?sort_by=... у одного, без параметров у другого — обычное дело в
        # выгрузках) считался бы двумя разными URL, и «Всего URL» на своде
        # оказалось бы завышено, а трафик — раздроблен вместо суммирования.
        #
        # Источник url — своя колонка строки, если она есть в out (см.
        # комментарий в _apply_webmaster_columns): у одинаковых по тексту
        # заголовков разных видео self.query_url хранит только один адрес и
        # схлопнул бы их в один и тот же "_url" на этом листе.
        url_col = self._find_row_url_col(work)
        if url_col is not None:
            work["_url"] = work[url_col].map(self._normalize_wm_url)
        else:
            work["_url"] = work["Запрос"].map(self.query_url).map(self._normalize_wm_url)
        work = work[work["_url"].notna() & (work["_url"].astype(str) != "")]
        if work.empty:
            return None

        num_cols = [c for c in self.metric_cols if c in work.columns]
        if num_cols:
            url_level = work.groupby(keys + ["_url"], dropna=False)[num_cols].sum().reset_index()
        else:
            url_level = work.groupby(keys + ["_url"], dropna=False).size().reset_index(name="Запросов")

        cutoff = self.webmaster_cutoff_date
        cutoff_str = cutoff.strftime("%d.%m.%Y") if cutoff else "?"
        statuses, last_acc, seen = [], [], []
        for u in url_level["_url"]:
            norm = self._normalize_wm_url(u)
            rec = self.webmaster_index.get(norm) if norm else None
            if rec is None:
                statuses.append("Не найдено в Базе Я")
                last_acc.append("")
                seen.append("Неизвестно")
                continue
            statuses.append(rec["status"] or "-")
            la = rec.get("last_access")
            last_acc.append(la.strftime("%d.%m.%Y") if la else "")
            # См. комментарий в _apply_webmaster_columns: "Видел после X"
            # считаем только для URL, реально находящихся в индексе.
            if rec["status"] != "SEARCHABLE":
                seen.append("Нет")
            elif la and cutoff:
                seen.append("Да" if la >= cutoff else "Нет")
            else:
                seen.append("Неизвестно")

        url_level = url_level.rename(columns={"_url": "Ссылка"})
        url_level["Статус в Базе Я"] = statuses
        url_level["Дата последнего визита робота"] = last_acc
        url_level[f"Видел после {cutoff_str}"] = seen
        sort_keys = [k for k in ("ID рубрики", "ID подрубрики") if k in url_level.columns]
        if sort_keys:
            url_level = url_level.sort_values(sort_keys)
        return url_level.reset_index(drop=True)

    def _build_indexation_rubric_sheet(self, url_df):
        """Свод по рубрикам для отчёта об индексации — отдельным листом, а не
        поверх build_rubric_summary(): так ноль риска для уже проверенного
        листа «Свод по рубрикам»."""
        if url_df is None or not len(url_df) or "Основная рубрика" not in url_df.columns:
            return None
        seen_col = next((c for c in url_df.columns if str(c).startswith("Видел после")), None)

        d = url_df.copy()
        d["_indexed"] = (d["Статус в Базе Я"] == "SEARCHABLE").astype(int)
        d["_notfound"] = (d["Статус в Базе Я"] == "Не найдено в Базе Я").astype(int)
        agg_map = {"Всего URL": ("Ссылка", "count"),
                  "Проиндексировано, шт": ("_indexed", "sum"),
                  "Не найдено в Базе Я, шт": ("_notfound", "sum")}
        if seen_col:
            d["_seen"] = (d[seen_col] == "Да").astype(int)
            agg_map[f"{seen_col}, шт"] = ("_seen", "sum")

        res = d.groupby("Основная рубрика", dropna=False).agg(**agg_map).reset_index()
        res["Проиндексировано, %"] = (100 * res["Проиндексировано, шт"] / res["Всего URL"]).round(1)
        res["Не найдено в Базе Я, %"] = (100 * res["Не найдено в Базе Я, шт"] / res["Всего URL"]).round(1)
        if seen_col:
            res[f"{seen_col}, %"] = (100 * res[f"{seen_col}, шт"] / res["Всего URL"]).round(1)
        return res.sort_values("Всего URL", ascending=False).reset_index(drop=True)

    def _compute_subrubric_tags(self, struct, prev_idx, last_idx):
        """Тег тренда ('grown'/'fallen'/'zero'/'flat'/None) для КАЖДОЙ
        подрубрики в struct — правило то же самое, что красит кнопки-фильтры
        слева (см. _classify_subrubric_tag). struct — обязательно СНИМОК
        (см. _snapshot_struct), не self.struct: вызывается из фонового
        потока экспорта, трогать живую структуру нельзя (тот же принцип,
        что и во всех остальных экспортных методах)."""
        tags = {}
        for rub, subs in struct.items():
            for sub, qs in subs.items():
                sums = self._metric_sums(qs)
                tags[(rub, sub)] = self._classify_subrubric_tag(sums, prev_idx, last_idx)
        return tags

    def _build_indexation_trend_sheet(self, url_df, struct_snapshot=None):
        """Свод по индексации в разрезе тренда: Все / Выросшие / Упавшие /
        Нулевые / Без изменений — одним листом сразу на все сегменты, вместо
        того чтобы вручную переключать фильтр слева и выгружать заново под
        каждый сегмент.

        С v1.16.1 тренд считается ПО ПОДРУБРИКЕ ЦЕЛИКОМ — ТОЧНО ТАК ЖЕ, как
        кнопки-фильтры слева в интерфейсе (тем же правилом,
        _classify_subrubric_tag, через _compute_subrubric_tags). Раньше (до
        v1.16.1) лист классифицировал тренд по КАЖДОМУ URL отдельно — это
        было осознанное решение v1.15.0 «точнее», но на практике вызвало
        вызывало расхождение со строкой ИТОГО под деревом, поэтому с v1.16.1
        базу расчёта унифицировали — теперь одно и то же видео либо целиком
        в «выросших», либо целиком в «упавших», ровно как в интерфейсе, и
        сумма сегментов всегда равна общему числу залитых URL.

        struct_snapshot — снимок структуры (см. _snapshot_struct), ОБЯЗАТЕЛЕН
        для подрубричной классификации: без него подрубрику URL не
        определить, и функция возвращает None."""
        if url_df is None or not len(url_df):
            return None
        prev_idx, last_idx = self._get_period_indices()
        if prev_idx is None or last_idx is None:
            return None   # нечего сравнивать без двух выбранных периодов
        if prev_idx >= len(self.metric_cols) or last_idx >= len(self.metric_cols):
            return None
        if struct_snapshot is None:
            return None
        if "Основная рубрика" not in url_df.columns or "Подрубрика" not in url_df.columns:
            return None   # без разметки по рубрикам подрубрику URL не определить

        tags = self._compute_subrubric_tags(struct_snapshot, prev_idx, last_idx)
        tag_label = {"grown": "📈 Выросшие", "fallen": "📉 Упавшие",
                     "zero": "⚪ Нулевые", "flat": "➖ Без изменений"}

        seen_col = next((c for c in url_df.columns if str(c).startswith("Видел после")), None)
        d = url_df.copy()
        d["_сегмент"] = [tag_label.get(tags.get((rub, sub)), "")
                         for rub, sub in zip(d["Основная рубрика"], d["Подрубрика"])]
        d["_indexed"] = (d["Статус в Базе Я"] == "SEARCHABLE").astype(int)
        d["_notfound"] = (d["Статус в Базе Я"] == "Не найдено в Базе Я").astype(int)
        if seen_col:
            d["_seen"] = (d[seen_col] == "Да").astype(int)

        # Заголовок колонки прямо говорит базу расчёта — теперь она совпадает
        # с интерфейсом, чтобы база расчёта была явно видна в заголовке.
        seg_col = "Сегмент (тренд подрубрики, как в интерфейсе)"

        def _agg_segment(label, frame):
            total = len(frame)
            row = {seg_col: label, "Всего URL": total,
                  "Проиндексировано, шт": int(frame["_indexed"].sum()),
                  "Не найдено в Базе Я, шт": int(frame["_notfound"].sum())}
            row["Проиндексировано, %"] = round(100 * row["Проиндексировано, шт"] / total, 1) if total else 0.0
            row["Не найдено в Базе Я, %"] = round(100 * row["Не найдено в Базе Я, шт"] / total, 1) if total else 0.0
            if seen_col:
                seen_n = int(frame["_seen"].sum())
                row[f"{seen_col}, шт"] = seen_n
                row[f"{seen_col}, %"] = round(100 * seen_n / total, 1) if total else 0.0
            return row

        rows = [_agg_segment("Все (итого)", d)]
        for label in ("📈 Выросшие", "📉 Упавшие", "⚪ Нулевые", "➖ Без изменений"):
            rows.append(_agg_segment(label, d[d["_сегмент"] == label]))
        return pd.DataFrame(rows)


def main():
    app = QueryClustererApp()
    app.mainloop()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
