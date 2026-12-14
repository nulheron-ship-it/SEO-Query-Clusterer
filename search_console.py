# -*- coding: utf-8 -*-
"""
=====================================================================
  ДАННЫЕ ПОИСКОВЫХ КОНСОЛЕЙ (search_console.py)
  Яндекс.Вебмастер API + Google Search Console API

  Подтягивает по вашим запросам реальные позиции, показы и клики и
  стыкует их с результатом кластеризации. Никаких платных SERP-сервисов
  и никакого парсинга выдачи: только официальные API вашего же сайта.

  Зависимостей нет — всё на requests, который в проекте уже есть.

  Разработчик: Pavel Rylou
=====================================================================
"""

import os
import re
import sys
import json
import time
import hashlib

import requests
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _writable_dir():
    """Папка, куда можно писать. В собранном .exe __file__ указывает во временную
    распаковку, которая стирается при выходе, — пишем рядом с самим .exe."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return BASE_DIR


CONFIG_FILE = os.path.join(_writable_dir(), "search_console_config.json")
CACHE_DIR = os.path.join(_writable_dir(), "sc_cache")

YA_API = "https://api.webmaster.yandex.net/v4"
G_TOKEN_URL = "https://oauth2.googleapis.com/token"
G_API = "https://www.googleapis.com/webmasters/v3"

DEFAULT_CONFIG = {
    "yandex_token": "",
    "yandex_host_id": "",
    "google_client_id": "",
    "google_client_secret": "",
    "google_refresh_token": "",
    "google_site": "",
    "days": 28,
    "cache_hours": 24,
}


# =====================================================================
#  Конфигурация
# =====================================================================
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        # В файле лежат OAuth-токен Яндекса и refresh_token Google — бессрочный
        # доступ к консоли. На Windows вызов безвреден, на общей машине помогает.
        try:
            os.chmod(CONFIG_FILE, 0o600)
        except Exception:
            pass
        return True
    except Exception:
        return False


# =====================================================================
#  Кэш: повторный запуск не должен заново дёргать API
# =====================================================================
def _cache_path(key):
    # Хвост ключа (даты периода) раньше отрезался обрезкой до 120 символов, и два
    # разных периода одного сайта попадали в один файл — отдавались цифры не за тот
    # месяц. Поэтому к читаемому началу добавляем хэш ПОЛНОГО ключа.
    full = str(key)
    h = hashlib.sha1(full.encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^0-9a-zA-Zа-яА-Я._-]", "_", full)[:80]
    return os.path.join(CACHE_DIR, f"{safe}_{h}.json")


def cache_get(key, max_age_hours=24):
    path = _cache_path(key)
    if not os.path.exists(path):
        return None
    try:
        # было `if max_age_hours and ...`: при 0 проверка срока пропускалась
        # целиком и отдавался кэш любой давности
        age_h = float(max_age_hours or 0)
        if age_h <= 0 or (time.time() - os.path.getmtime(path)) > age_h * 3600:
            return None
        with open(path, "r", encoding="utf-8") as f:
            return pd.DataFrame(json.load(f))
    except Exception:
        return None


def cache_put(key, df):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        # Пишем во временный файл и переименовываем: обрыв на середине дампа
        # больше не превращает вчерашний рабочий кэш в обрезанный JSON.
        dst = _cache_path(key)
        tmp = dst + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(df.to_dict("records"), f, ensure_ascii=False)
        os.replace(tmp, dst)
    except Exception:
        pass


# =====================================================================
#  Нормализация запроса для стыковки
# =====================================================================
_SPACES = re.compile(r"\s+")


def norm_query(text):
    """Приводит запрос к виду, в котором его можно сопоставить с данными консоли.
    Консоли отдают запросы в нижнем регистре и слегка иначе расставляют пробелы."""
    t = str(text or "").lower().replace("ё", "е").strip()
    return _SPACES.sub(" ", t)


def _json_or_raise(r, who):
    """r.json() с понятным сообщением.

    В корпоративной сети прокси отдаёт 200 и HTML-страницу блокировки; без этой
    обёртки наружу летело «Expecting value: line 1 column 1 (char 0)», по которому
    невозможно понять, что произошло."""
    try:
        return r.json()
    except Exception:
        ctype = r.headers.get("Content-Type", "?")
        raise RuntimeError(f"{who}: сервер вернул не-JSON ответ ({ctype}). "
                           f"Начало ответа: {r.text[:200]}")


def _retry_after_seconds(r, default=5.0, cap=60.0):
    """Сколько ждать после 429. Часть шлюзов кладёт в Retry-After epoch-время,
    поэтому ограничиваем сверху, иначе поток уснёт на часы."""
    try:
        wait = float(r.headers.get("Retry-After", "") or 0)
    except Exception:
        wait = 0.0
    return min(max(wait, default), cap)


# =====================================================================
#  ЯНДЕКС.ВЕБМАСТЕР
# =====================================================================
def yandex_user_id(token, timeout=30):
    r = requests.get(f"{YA_API}/user/", headers={"Authorization": f"OAuth {token}"}, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Яндекс.Вебмастер: ошибка {r.status_code} — {r.text[:200]}")
    uid = _json_or_raise(r, "Яндекс.Вебмастер").get("user_id")
    if not uid:
        raise RuntimeError("Яндекс.Вебмастер: не удалось получить user_id — "
                           "проверьте OAuth-токен и его права.")
    return uid


def yandex_hosts(token, timeout=30):
    """Список сайтов, доступных этому токену. Нужен, чтобы выбрать host_id."""
    uid = yandex_user_id(token, timeout=timeout)
    r = requests.get(f"{YA_API}/user/{uid}/hosts/",
                     headers={"Authorization": f"OAuth {token}"}, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Яндекс.Вебмастер: ошибка {r.status_code} — {r.text[:200]}")
    return [{"host_id": h.get("host_id"), "url": h.get("ascii_host_url") or h.get("unicode_host_url")}
            for h in _json_or_raise(r, "Яндекс.Вебмастер").get("hosts", [])]


def _ya_parse_queries(payload):
    """Разбирает ответ /search-queries/popular/ в таблицу.

    Формат ответа терпим к вариациям: индикаторы приходят словарём
    {"TOTAL_SHOWS": N, "AVG_SHOW_POSITION": X}, но у части аккаунтов набор
    индикаторов другой, поэтому берём то, что пришло, и не падаем на отсутствии."""
    rows = []
    for q in (payload or {}).get("queries", []) or []:
        text = q.get("query_text")
        if not text:
            continue      # query_id — это хэш, он ни с чем не совпадёт, но раздувал знаменатель
        ind = q.get("indicators") or {}
        rows.append({
            "query_norm": norm_query(text),
            "Яндекс: показы": ind.get("TOTAL_SHOWS"),
            "Яндекс: клики": ind.get("TOTAL_CLICKS"),
            "Яндекс: позиция": ind.get("AVG_SHOW_POSITION"),
        })
    return pd.DataFrame(rows)


def yandex_fetch_queries(token, host_id, date_from, date_to,
                         progress=None, timeout=60, page_limit=100):
    """Популярные запросы сайта из Яндекс.Вебмастера.

    API отдаёт данные страницами; забираем, пока страницы не кончатся или пока
    не упрёмся в page_limit (страховка от бесконечного цикла)."""
    headers = {"Authorization": f"OAuth {token}"}
    uid = yandex_user_id(token, timeout=timeout)
    url = f"{YA_API}/user/{uid}/hosts/{host_id}/search-queries/popular/"
    frames, offset, page = [], 0, 0
    rl_retries = 0          # счётчик пауз по 429, иначе цикл вечный
    truncated = None
    while page < page_limit:
        params = {
            "order_by": "TOTAL_SHOWS",
            "query_indicator": ["TOTAL_SHOWS", "TOTAL_CLICKS", "AVG_SHOW_POSITION"],
            "date_from": date_from,
            "date_to": date_to,
            "offset": offset,
            "limit": 500,
        }
        try:
            r = requests.get(url, headers=headers, params=params, timeout=timeout)
        except requests.exceptions.RequestException as e:
            # v1.17.3: обрыв связи / таймаут на N-й странице раньше ронял всю
            # функцию и выбрасывал уже скачанные страницы
            if frames:
                truncated = (f"Сеть оборвалась на странице {page + 1} "
                             f"({type(e).__name__}). Данные неполные.")
                break
            raise
        if r.status_code == 429:
            # РАНЬШЕ ЗДЕСЬ БЫЛ ВЕЧНЫЙ ЦИКЛ: continue не увеличивал page, и при
            # исчерпанной квоте программа висла навсегда с паузами по 5 секунд.
            if rl_retries >= 5:
                if frames:
                    truncated = "Яндекс.Вебмастер вернул 429 (лимит запросов). Данные неполные."
                    break
                raise RuntimeError("Яндекс.Вебмастер: лимит запросов (429) не снялся "
                                   "за 5 попыток. Попробуйте позже.")
            rl_retries += 1
            time.sleep(_retry_after_seconds(r))
            continue
        if r.status_code != 200:
            if frames:
                truncated = (f"Яндекс.Вебмастер прервал выдачу на странице {page + 1} "
                             f"(ошибка {r.status_code}). Данные неполные.")
                break          # что-то уже забрали — отдаём, а не теряем всё
            raise RuntimeError(f"Яндекс.Вебмастер: ошибка {r.status_code} — {r.text[:200]}")
        # Бюджет пауз по 429 — на ПОДРЯД идущие отказы, а не на всю выкачку.
        # Иначе пять разрозненных 429 за сорок страниц исчерпывали лимит, и
        # выдача обрывалась с пометкой «данные неполные», хотя лимит давно снят.
        # Защита от вечного цикла сохраняется: пять отказов на одной странице
        # по-прежнему прекращают попытки.
        rl_retries = 0
        payload = _json_or_raise(r, "Яндекс.Вебмастер")
        # n_raw — сколько записей отдал API. Считать сдвиг по len(chunk) нельзя:
        # записи без query_text мы пропускаем, и offset уехал бы, потеряв страницы.
        n_raw = len((payload or {}).get("queries") or [])
        if not n_raw:
            break
        chunk = _ya_parse_queries(payload)
        if len(chunk):
            frames.append(chunk)
        got = sum(len(f) for f in frames)
        if progress:
            progress(got, None, f"Яндекс.Вебмастер: получено запросов — {got}")
        offset += n_raw
        page += 1
        # Неполная страница — надёжный признак конца выдачи. Поле count у части
        # аккаунтов означает размер текущей выборки, а не общее число, поэтому
        # опираемся сначала на размер страницы.
        if n_raw < params["limit"]:
            break
        # Поле count у части аккаунтов — размер ТЕКУЩЕЙ страницы, а не всего.
        # Раньше из-за этого выдача обрывалась ровно на 500 запросах, и в отчёт
        # молча уходила верхушка вместо всех данных. Как «всего» трактуем только
        # total, либо count, который заведомо больше страницы.
        total = payload.get("total")
        if total is None:
            c = payload.get("count")
            total = c if (isinstance(c, int) and c > params["limit"]) else None
        if total is not None and offset >= total:
            break
    else:
        truncated = truncated or (f"Достигнут лимит в {page_limit} страниц. "
                                  f"Данные могут быть неполными.")
    if truncated and progress:
        progress(sum(len(f) for f in frames), None, "ВНИМАНИЕ: " + truncated)
    if not frames:
        return pd.DataFrame(columns=["query_norm", "Яндекс: показы", "Яндекс: клики", "Яндекс: позиция"])
    return _collapse_duplicate_queries(pd.concat(frames, ignore_index=True))


# =====================================================================
#  GOOGLE SEARCH CONSOLE
# =====================================================================
def google_access_token(client_id, client_secret, refresh_token, timeout=30):
    """Меняет долгоживущий refresh_token на access_token. Обычный POST — именно
    поэтому не нужны google-библиотеки и вес .exe не растёт."""
    r = requests.post(G_TOKEN_URL, data={
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Google OAuth: ошибка {r.status_code} — {r.text[:200]}")
    tok = _json_or_raise(r, "Google OAuth").get("access_token")
    if not tok:
        raise RuntimeError("Google OAuth: сервер не вернул access_token.")
    return tok


def google_sites(access_token, timeout=30):
    r = requests.get(f"{G_API}/sites",
                     headers={"Authorization": f"Bearer {access_token}"}, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Google Search Console: ошибка {r.status_code} — {r.text[:200]}")
    return [s.get("siteUrl") for s in _json_or_raise(r, "Google Search Console").get("siteEntry", [])]


def _collapse_duplicate_queries(df):
    """Схлопывает строки с одинаковым query_norm, СУММИРУЯ показы и клики и
    усредняя позицию по показам.

    Зачем: query_norm складывает регистр, ё→е и лишние пробелы, поэтому два
    разных запроса из консоли («ёлка» и «елка») дают один ключ. Раньше здесь
    стоял drop_duplicates(), то есть вторая строка просто ВЫБРАСЫВАЛАСЬ вместе
    со своими показами и кликами — суммы на листе «Видимость по рубрикам»
    молча занижались, причём тем сильнее, чем больше в тематике слов с «ё».

    Позиция — средневзвешенная по показам (обычное среднее, если показов нет):
    складывать позиции в выдаче бессмысленно, а простое среднее «1-я позиция с
    двумя показами» и «50-я с десятью тысячами» одинаково не отражает.
    """
    if df is None or not len(df) or "query_norm" not in df.columns:
        return df
    if not df["query_norm"].duplicated().any():
        return df

    show_cols = [c for c in df.columns if str(c).endswith(": показы")]
    click_cols = [c for c in df.columns if str(c).endswith(": клики")]
    pos_cols = [c for c in df.columns if str(c).endswith(": позиция")]
    other_cols = [c for c in df.columns
                  if c != "query_norm" and c not in show_cols + click_cols + pos_cols]

    work = df.copy()
    for c in show_cols + click_cols + pos_cols:
        work[c] = pd.to_numeric(work[c], errors="coerce")

    # вес для средней позиции — показы того же источника (Яндекс/Google)
    weight_for = {}
    for pc in pos_cols:
        prefix = str(pc).rsplit(":", 1)[0]
        match = next((c for c in show_cols if str(c).startswith(prefix)), None)
        weight_for[pc] = match

    parts = []
    grouped = work.groupby("query_norm", sort=False)
    if show_cols or click_cols:
        parts.append(grouped[show_cols + click_cols].sum(min_count=1))
    for pc in pos_cols:
        w = weight_for.get(pc)
        if w:
            wt = work[w].fillna(0)
            tmp = work[["query_norm"]].copy()
            tmp["_num"] = work[pc] * wt
            tmp["_den"] = wt.where(work[pc].notna())
            g = tmp.groupby("query_norm", sort=False)[["_num", "_den"]].sum(min_count=1)
            # float("nan"), а не pd.NA: с pd.NA колонка ушла бы в object и
            # деление дало бы не число, а объектный тип
            weighted = g["_num"] / g["_den"].replace(0, float("nan"))
            plain = grouped[pc].mean()
            # если показов нет вовсе (все нули) — честное обычное среднее
            parts.append(weighted.fillna(plain).rename(pc))
        else:
            parts.append(grouped[pc].mean().rename(pc))
    if other_cols:
        parts.append(grouped[other_cols].first())

    res = pd.concat(parts, axis=1).reset_index()
    return res[[c for c in df.columns if c in res.columns]]


def _g_parse_rows(payload):
    rows = []
    for row in (payload or {}).get("rows", []) or []:
        keys = row.get("keys") or [""]
        rows.append({
            "query_norm": norm_query(keys[0]),
            "Google: показы": row.get("impressions"),
            "Google: клики": row.get("clicks"),
            "Google: позиция": row.get("position"),
        })
    return pd.DataFrame(rows)


def google_fetch_queries(access_token, site_url, start_date, end_date,
                         progress=None, timeout=90, row_limit=25000, page_limit=40):
    """Запросы сайта из Search Console. API отдаёт максимум 25 000 строк за раз,
    поэтому листаем через startRow."""
    url = f"{G_API}/sites/{requests.utils.quote(site_url, safe='')}/searchAnalytics/query"
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    frames, start_row, page = [], 0, 0
    rl_retries = 0
    truncated = None
    while page < page_limit:
        body = {
            "startDate": start_date,
            "endDate": end_date,
            "dimensions": ["query"],
            "rowLimit": row_limit,
            "startRow": start_row,
        }
        try:
            r = requests.post(url, headers=headers, json=body, timeout=timeout)
        except requests.exceptions.RequestException as e:
            # v1.17.3: см. yandex_fetch_queries — отдаём уже скачанное
            if frames:
                truncated = (f"Сеть оборвалась на странице {page + 1} "
                             f"({type(e).__name__}). Данные неполные.")
                break
            raise
        if r.status_code == 429:
            # Тот же вечный цикл, что и в Яндексе: page не рос.
            if rl_retries >= 5:
                if frames:
                    truncated = "Search Console вернул 429 (лимит запросов). Данные неполные."
                    break
                raise RuntimeError("Google Search Console: лимит запросов (429) не снялся "
                                   "за 5 попыток. Попробуйте позже.")
            rl_retries += 1
            time.sleep(_retry_after_seconds(r))
            continue
        if r.status_code != 200:
            if frames:
                # access_token живёт около часа: на длинной выкачке сюда прилетает
                # 401, и раньше половина данных молча уходила в отчёт как полные
                truncated = (f"Search Console прервал выдачу на странице {page + 1} "
                             f"(ошибка {r.status_code}). Данные неполные.")
                break
            raise RuntimeError(f"Google Search Console: ошибка {r.status_code} — {r.text[:200]}")
        rl_retries = 0          # см. комментарий в yandex_fetch_queries
        chunk = _g_parse_rows(_json_or_raise(r, "Google Search Console"))
        if not len(chunk):
            break
        frames.append(chunk)
        got = sum(len(f) for f in frames)
        if progress:
            progress(got, None, f"Search Console: получено запросов — {got}")
        if len(chunk) < row_limit:
            break
        start_row += len(chunk)
        page += 1
    else:
        truncated = truncated or (f"Достигнут лимит в {page_limit} страниц. "
                                  f"Данные могут быть неполными.")
    if truncated and progress:
        progress(sum(len(f) for f in frames), None, "ВНИМАНИЕ: " + truncated)
    if not frames:
        return pd.DataFrame(columns=["query_norm", "Google: показы", "Google: клики", "Google: позиция"])
    return _collapse_duplicate_queries(pd.concat(frames, ignore_index=True))


# =====================================================================
#  Стыковка с результатом кластеризации
# =====================================================================
SC_COLS = ["Яндекс: позиция", "Яндекс: показы", "Яндекс: клики",
           "Google: позиция", "Google: показы", "Google: клики"]


def attach(out_df, sc_frames, query_col="Запрос"):
    """Приклеивает данные консолей к таблице результата по тексту запроса.

    Сопоставление идёт по нормализованному тексту (нижний регистр, ё→е, схлопнутые
    пробелы) — консоли отдают запросы не буква в букву так, как они лежат у вас.
    Строки, которых в консоли нет, остаются пустыми: это нормально, значит по ним
    сайт не показывался.
    """
    if out_df is None or not len(out_df) or not sc_frames:
        return out_df, {}
    if query_col not in out_df.columns:
        return out_df, {}
    res = out_df.copy()
    key = res[query_col].map(norm_query)
    stats = {}
    for name, sc in sc_frames.items():
        if sc is None or not len(sc):
            continue
        # Тем же способом, а не drop_duplicates: данные могли прийти из кэша,
        # записанного прошлой версией, где дубликаты ещё выбрасывались
        sc = _collapse_duplicate_queries(sc).set_index("query_norm")
        for col in sc.columns:
            res[col] = key.map(sc[col])
        matched = key.isin(sc.index).sum()
        stats[name] = {"строк_в_консоли": int(len(sc)),
                       "совпало_с_вашими": int(matched),
                       "процент": round(100.0 * matched / len(res), 1) if len(res) else 0.0}
    return res, stats


def visibility_summary(out_df, keys=None, top_n=10):
    """Лист «Видимость по рубрикам»: средняя позиция, показы, клики и доля запросов
    в ТОП-N по каждой подрубрике. Считается только по тем строкам, где данные есть."""
    if out_df is None or not len(out_df):
        return None
    have = [c for c in SC_COLS if c in out_df.columns]
    if not have:
        return None
    if keys is None:
        keys = [k for k in ("Основная рубрика", "Подрубрика") if k in out_df.columns]
    if not keys:
        return None

    g = out_df.groupby(keys, dropna=False)
    parts = [g.size().rename("Запросов")]
    for src, pos_col in (("Яндекс", "Яндекс: позиция"), ("Google", "Google: позиция")):
        if pos_col not in out_df.columns:
            continue
        pos = pd.to_numeric(out_df[pos_col], errors="coerce")
        tmp = out_df[keys].copy()
        tmp["_pos"] = pos
        gg = tmp.groupby(keys, dropna=False)["_pos"]
        parts.append(gg.mean().round(1).rename(f"{src}: средняя позиция"))
        parts.append(gg.count().rename(f"{src}: запросов с данными"))
        tmp["_top"] = (pos <= top_n).astype(float).where(pos.notna())
        parts.append((100 * tmp.groupby(keys, dropna=False)["_top"].mean())
                     .round(1).rename(f"{src}: в ТОП-{top_n}, %"))
        for metric in (f"{src}: показы", f"{src}: клики"):
            if metric in out_df.columns:
                m = out_df[keys].copy()
                m["_v"] = pd.to_numeric(out_df[metric], errors="coerce")
                parts.append(m.groupby(keys, dropna=False)["_v"].sum().rename(f"Σ {metric}"))

    res = pd.concat(parts, axis=1).reset_index()
    sort_col = next((c for c in res.columns if c.endswith("средняя позиция")), None)
    if sort_col:
        res = res.sort_values(sort_col, na_position="last")
    return res.reset_index(drop=True)
