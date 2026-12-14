# -*- coding: utf-8 -*-
"""
=====================================================================
  МОДУЛЬ ИИ-АССИСТЕНТА ДЛЯ SEO-QUERY-CLUSTERER (ai_engine.py)
  Поддержка OpenRouter (бесплатные модели) и NVIDIA NIM (1-2 потока)
  Сценарии: Разбор «Разного», Генератор RegEx-правил, Разметка интентов
=====================================================================
"""

import os
import sys
import json
import time
import re
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import OrderedDict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _writable_dir():
    """Папка, куда МОЖНО писать настройки.
    В собранном .exe __file__ указывает во временную распаковку (_MEIPASS),
    которая удаляется при выходе — настройки бы терялись. Поэтому в режиме exe
    пишем рядом с самим .exe."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return BASE_DIR


CONFIG_FILE = os.path.join(_writable_dir(), "ai_config.json")

# Кэш бесплатных моделей OpenRouter (1 час)
_openrouter_cache = {"ts": 0, "models": []}
_OPENROUTER_CACHE_TTL = 3600

# Предустановленный список проверенных моделей NVIDIA NIM с идеальным русским языком
NVIDIA_NIM_MODELS = [
    ("deepseek-ai/deepseek-v3", "🇷🇺 [RU: Отлично] DeepSeek V3 — флагман с идеальным русским"),
    ("deepseek-ai/deepseek-r1", "🇷🇺 [RU: Отлично] DeepSeek R1 — глубокое рассуждение (Reasoning)"),
    ("qwen/qwen2.5-72b-instruct", "🇷🇺 [RU: Отлично] Qwen 2.5 72B — эталон русской морфологии"),
    ("meta/llama-3.3-70b-instruct", "🇷🇺 [RU: Хорошо] Llama 3.3 70B — мощная мультиязычная модель"),
    ("mistralai/mistral-large-2-instruct", "🇷🇺 [RU: Хорошо] Mistral Large 2 — высокая точность"),
]

# Стандартная таксономия видео-интентов
INTENT_CATEGORIES = [
    "How-To / Обучение",
    "Обзор / Тест / Сравнение",
    "Геймплей / Летсплей",
    "Шоу / Развлечения / Юмор",
    "Справка / Факт / Новости",
    "Коммерческий / Покупка",
    "Другое / Общее"
]


def evaluate_russian_quality(model_id: str, model_name: str = "", description: str = ""):
    """
    Оценивает пригодность модели для работы с русским языком.
    Возвращает:
      ('excellent', '🇷🇺 [RU: Отлично]') — DeepSeek, Qwen, Gemini, Claude, GPT-4, GPT-OSS, GLM
      ('good', '🇷🇺 [RU: Хорошо]')       — Llama 3/4, Mistral/Mixtral, Gemma, Nemotron, Command-R
      (None, None)                      — не подходит для русского языка / отсеивается
    """
    id_lower = model_id.lower()
    name_lower = (model_name or "").lower()

    # 1. Жесткий Blacklist: узкоспециализированные модели для кода, аудио/музыки, зрения, safety
    blacklist_terms = [
        "code", "coder", "starcoder", "clip", "lyria", "vl", "vision",
        "safety", "guard", "embed", "note-preview", "laguna", "tinyllama",
        "smollm", "phi-3-mini", "openchat", "wizardlm", "reflection"
    ]
    for bl in blacklist_terms:
        if bl in id_lower or bl in name_lower:
            return None, None

    # 2. Tier 1: Отличный русский язык (лидеры)
    tier1_patterns = [
        r"deepseek",
        r"qwen",
        r"gemini",
        r"claude",
        r"gpt-4",
        r"gpt-oss",
        r"glm",
    ]
    for pat in tier1_patterns:
        if re.search(pat, id_lower) or re.search(pat, name_lower):
            return "excellent", "🇷🇺 [RU: Отлично]"

    # 3. Tier 2: Хороший русский язык (качественные мультиязычные)
    tier2_patterns = [
        r"gemma",
        r"llama-3",
        r"llama-4",
        r"mistral",
        r"mixtral",
        r"nemotron-3",
        r"nemotron-3\.5",
        r"command-r",
        r"openrouter/free",
    ]
    for pat in tier2_patterns:
        if re.search(pat, id_lower) or re.search(pat, name_lower):
            return "good", "🇷🇺 [RU: Хорошо]"

    return None, None



def load_ai_config():
    """Загружает настройки ИИ из ai_config.json."""
    default_cfg = {
        "provider": "openrouter",
        "openrouter_api_key": "",
        "openrouter_model": "deepseek/deepseek-chat:free",
        "nvidia_api_key": "",
        "nvidia_model": "deepseek-ai/deepseek-v3",
        "num_threads": 2,
        "batch_size": 40
    }
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                default_cfg.update(loaded)
        except Exception:
            pass
    return default_cfg


def save_ai_config(cfg):
    """Сохраняет настройки ИИ в ai_config.json."""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def cached_openrouter_models():
    """Список моделей ИЗ КЭША, без обращения к сети.

    Нужен на старте окна: раньше конструктор настроек ходил в OpenRouter
    синхронно, и без интернета (или через тормозящий прокси) окно не появлялось
    до 12 секунд."""
    return _openrouter_cache["models"] or []


def fetch_openrouter_free_models(force_refresh=False):
    """
    Динамически опрашивает API OpenRouter (https://openrouter.ai/api/v1/models)
    и возвращает список актуальных бесплатных моделей, отфильтрованных
    специально для качественной работы с русским языком.
    """
    now = time.time()
    if not force_refresh and _openrouter_cache["models"] and (now - _openrouter_cache["ts"] < _OPENROUTER_CACHE_TTL):
        return _openrouter_cache["models"]

    try:
        resp = requests.get(
            "https://openrouter.ai/api/v1/models",
            timeout=12,
            headers={"User-Agent": "SEO-Query-Clusterer-AI/1.19.1"}
        )
        if resp.status_code != 200:
            return _openrouter_cache["models"] or []

        data = resp.json().get("data", [])
        free_models = []
        for m in data:
            try:
                pricing = m.get("pricing") or {}

                # Проверяем бесплатность ЧИСЛОМ. Раньше сравнивались строки со
                # списком ("0", "0.0", ""), и вполне бесплатные модели с ценой
                # "0.00000000" или "0e-7" молча пропадали из списка выбора.
                def _is_zero(v):
                    try:
                        return float(v if v not in (None, "") else 0) == 0.0
                    except (TypeError, ValueError):
                        return False

                if not (_is_zero(pricing.get("prompt")) and _is_zero(pricing.get("completion"))):
                    continue

                mid = m.get("id", "").strip()
                if not mid:
                    continue

                # Только модели для текста
                arch = m.get("architecture") or {}
                out_mods = arch.get("output_modalities") or ["text"]
                if "text" not in out_mods:
                    continue

                name = m.get("name") or mid
                desc = m.get("description", "")

                # ФИЛЬТРАЦИЯ ПО КАЧЕСТВУ РУССКОГО ЯЗЫКА
                tier, badge = evaluate_russian_quality(mid, name, desc)
                if not tier:
                    # Модель отсеивается (не подходит для русского)
                    continue

                try:
                    ctx = int(m.get("context_length") or 0)
                except (TypeError, ValueError):
                    ctx = 0      # строковый context_length молча отсеивал модель
                display_name = f"{badge} {name} ({ctx // 1000}k ctx)"

                free_models.append({
                    "id": mid,
                    "name": display_name,
                    "tier": tier,
                    "context": ctx,
                    "description": desc[:120]
                })
            except Exception:
                continue

        # Сортировка: сначала Tier 1 ('excellent'), затем Tier 2 ('good'), затем по имени
        tier_order = {"excellent": 0, "good": 1}
        free_models.sort(key=lambda x: (tier_order.get(x["tier"], 2), x["name"].lower()))

        _openrouter_cache["ts"] = now
        _openrouter_cache["models"] = free_models
        return free_models
    except Exception as e:
        print(f"[OpenRouter API Error] {e}", file=sys.stderr)
        return _openrouter_cache["models"] or []


def _safe_threads(num_threads, cap=2, default=2):
    """ai_config.json правится руками; строка «два» роняла операцию уже после
    подготовки батчей, из середины функции."""
    try:
        n = int(num_threads)
    except (TypeError, ValueError):
        n = default
    return min(max(1, n), cap)


def _safe_batch_size(batch_size, default=40, cap=500):
    """То же самое, но для размера пакета. Он тоже берётся из ai_config.json,
    который правится руками, и до сих пор не проверялся вообще: "batch_size": 0
    роняло разбор в range() с «arg 3 must not be zero», а строка "40" — в
    TypeError, причём уже после сбора задач, на полпути."""
    try:
        n = int(batch_size)
    except (TypeError, ValueError):
        n = default
    if n <= 0:
        n = default
    return min(n, cap)


def _sleep_cancellable(seconds, cancel_event=None, step=0.4):
    """Пауза, которую можно прервать. Сплошной time.sleep держал поток в пуле,
    а выход из `with ThreadPoolExecutor` ждёт все потоки — отмена не срабатывала."""
    if not cancel_event:
        time.sleep(seconds)
        return
    end = time.time() + seconds
    while time.time() < end:
        if cancel_event.is_set():
            return
        time.sleep(min(step, max(0.0, end - time.time())))


def call_llm_chat(messages, provider, api_key, model, timeout=70, max_retries=2,
                  cancel_event=None):
    """
    Универсальный вызов Chat Completions для OpenRouter и NVIDIA NIM.
    Возвращает строку ответа модели или вызывает исключение.

    cancel_event — если передан, проверяется перед каждой попыткой и внутри пауз,
    чтобы «Отмена» в интерфейсе не ждала доигрывания всех запущенных батчей.
    """
    if provider == "openrouter":
        url = "https://openrouter.ai/api/v1/chat/completions"
        clean_model = model[len("openrouter/"):] if model.startswith("openrouter/") else model
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "X-Title": "SEO-Query-Clusterer",
            "Content-Type": "application/json"
        }
        payload = {
            "model": clean_model,
            "messages": messages,
            "temperature": 0.2,
            # 2048 не хватало: батч из 35-50 записей с кириллицей (2-3 токена на
            # слово) обрывался на середине, JSON не разбирался, и терялись ВСЕ
            # записи батча, включая уже классифицированные
            "max_tokens": 4096
        }
    elif provider == "nvidia_nim":
        url = "https://integrate.api.nvidia.com/v1/chat/completions"
        clean_model = model[len("nvidia_nim/"):] if model.startswith("nvidia_nim/") else model
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": clean_model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 4096
        }
    else:
        raise ValueError(f"Неизвестный провайдер: {provider}")

    last_err = None
    for attempt in range(max_retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Операция отменена пользователем.")
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
            if resp.status_code == 200:
                res_json = resp.json()
                choices = res_json.get("choices", [])
                if choices:
                    # ВАЖНО: .get(key, default) возвращает None, если ключ есть, но
                    # значение null. Провайдеры штатно отдают "content": null
                    # (reasoning-модели, отказы, сбой апстрима) — раньше None улетал
                    # дальше и падал на .strip() уже в вызывающем коде.
                    msg = choices[0].get("message") or {}
                    content = msg.get("content") or ""
                    if content.strip():
                        return content
                    raise ValueError("Модель вернула пустой ответ (content). Попробуйте другую модель.")
                # Провайдер может отдать 200 с телом {"error": {...}} — показываем причину,
                # а не безликое «Пустой ответ от модели»
                err_obj = res_json.get("error")
                if isinstance(err_obj, dict) and err_obj.get("message"):
                    raise ValueError(f"Ошибка провайдера: {str(err_obj['message'])[:200]}")
                raise ValueError("Пустой ответ от модели.")
            elif resp.status_code == 429:
                last_err = f"Превышен лимит запросов (Rate Limit 429): {resp.text[:150]}"
                if attempt < max_retries:
                    # Уважаем Retry-After, если он пришёл
                    try:
                        wait = float(resp.headers.get("Retry-After", "") or 0)
                    except Exception:
                        wait = 0
                    # Потолок обязателен: на бесплатных моделях Retry-After — это
                    # время до сброса СУТОЧНОГО лимита, а часть шлюзов кладёт туда
                    # epoch-время. Без потолка поток засыпал на часы, и отмена
                    # с закрытием окна переставали работать.
                    _sleep_cancellable(min(max(wait, 2.5 * (attempt + 1)), 30.0), cancel_event)
                continue
            elif 400 <= resp.status_code < 500 and resp.status_code not in (408, 425, 429):
                # Неверный ключ, нет средств, нет такой модели, слишком большой
                # запрос (413) — повторять бессмысленно. Раньше в списке было
                # только пять кодов, а 413/422/451 честно перевыпрашивались
                # по 3 раза подряд на каждом батче.
                raise RuntimeError(f"Ошибка API ({resp.status_code}): {resp.text[:200]}")
            else:
                raise ValueError(f"Ошибка API ({resp.status_code}): {resp.text[:200]}")
        except RuntimeError:
            raise
        except Exception as e:
            last_err = str(e)
            if attempt < max_retries:
                _sleep_cancellable(1.5 * (attempt + 1), cancel_event)
    raise RuntimeError(last_err or "Не удалось получить ответ от ИИ.")


def _clean_json_response(raw_text):
    """Извлекает валидный JSON из ответа модели, убирая markdown-блоки ```json ... ```."""
    text = raw_text.strip()
    # Убираем обертку ```json ... ``` если есть
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
    if match:
        text = match.group(1).strip()
    return text


def _extract_items(raw_text, list_keys=("results", "assignments", "data", "items", "output")):
    """Достаёт список словарей из ответа модели, терпимо к формату.

    Бесплатные модели часто отвечают не строго по инструкции: то голым массивом
    `[...]`, то под другим ключом, то с текстом до/после JSON. Раньше такой батч
    молча терялся (падал на .get) и все его запросы уходили в «разное».
    Возвращает список элементов (может быть пустым)."""
    text = _clean_json_response(raw_text)

    def _as_items(obj):
        if isinstance(obj, list):
            return [x for x in obj if isinstance(x, dict)]
        if isinstance(obj, dict):
            for k in list_keys:
                if isinstance(obj.get(k), list):
                    return [x for x in obj[k] if isinstance(x, dict)]
            # единственное значение-список под любым ключом
            lists = [v for v in obj.values() if isinstance(v, list)]
            if len(lists) == 1:
                return [x for x in lists[0] if isinstance(x, dict)]
            # сам объект — одна запись
            if "query" in obj:
                return [obj]
        return []

    try:
        return _as_items(json.loads(text))
    except Exception:
        pass
    # JSON внутри текста: пробуем вырезать массив или объект
    for pat in (r"\[[\s\S]*\]", r"\{[\s\S]*\}"):
        m = re.search(pat, text)
        if m:
            try:
                return _as_items(json.loads(m.group(0)))
            except Exception:
                continue
    # Последняя попытка: ответ обрезан по лимиту токенов, закрывающей скобки нет.
    # Раньше здесь терялся весь батч, хотя модель успела корректно разобрать
    # большую его часть. Собираем все целые объекты, что успели прийти.
    salvaged = []
    for m in re.finditer(r"\{[^{}]*\}", text):
        try:
            obj = json.loads(m.group(0))
        except Exception:
            continue
        if isinstance(obj, dict):
            salvaged.append(obj)
    return salvaged


_NORM_KEY_RE = re.compile(r"\s+")


def _norm_key(text):
    """Ключ для сверки запроса, который вернула модель, с запросом из структуры.

    Модели регулярно меняют регистр, схлопывают пробелы, пишут «е» вместо «ё»,
    убирают кавычки-ёлочки. При сверке строка в строку такой ответ считался
    непонятым, запрос оставался в «разном», и пользователь видел «перераспределено
    3 из 900» без единой ошибки — все батчи формально успешны."""
    t = (text or "").strip().lower().replace("\u0451", "\u0435")
    t = t.replace("\u00ab", "").replace("\u00bb", "").replace('"', "")
    return _NORM_KEY_RE.sub(" ", t)


def _pick(d, *names):
    """Первое непустое строковое значение из возможных названий полей."""
    for n in names:
        v = d.get(n)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def test_ai_connection(provider, api_key, model):
    """Проверяет работоспособность API-ключа и модели."""
    if not api_key or not api_key.strip():
        return False, "API-ключ не заполнен."
    if not model or not model.strip():
        return False, "Модель не выбрана."

    messages = [
        {"role": "system", "content": "You are an assistant. Answer with one word: 'OK'."},
        {"role": "user", "content": "Ping test."}
    ]
    try:
        resp = call_llm_chat(messages, provider, api_key, model, timeout=20, max_retries=1)
        if resp and len(resp.strip()) > 0:
            return True, f"Соединение успешно! Модель ответила: {resp.strip()[:40]}"
        return False, "Модель вернула пустой ответ."
    except Exception as e:
        return False, str(e)


# =====================================================================
#  СЦЕНАРИЙ А: Разбор группы «Разное» (AI Dissolver)
# =====================================================================
def _is_diffuse(subname):
    """Является ли подрубрика «неразобранной» (её и разбирает ИИ).

    ВАЖНО: признак определяется ТОЛЬКО по названию подрубрики. Раньше для рубрики
    «Другое» условие было «... or rub == 'Другое'», из-за чего в разбор попадали и
    уже названные подрубрики — и их запросы дублировались (оставались в своей
    подрубрике И уезжали в новую). Здесь единый признак для сбора и применения."""
    s = (subname or "").strip().lower()
    return s.startswith("разное") or s in ("другое", "прочее", "")


def run_ai_dissolve_diffuse(
    struct,
    target_rubric=None,
    provider="openrouter",
    api_key="",
    model="",
    num_threads=2,
    batch_size=35,
    progress_callback=None,
    cancel_event=None
):
    """
    Находит все запросы из подрубрик 'разное', 'разное (N)' или 'Другое'
    и перераспределяет их по смыслу в 1-2 параллельных потока с расчетом ETA.
    """
    if not api_key:
        raise ValueError("API-ключ ИИ не задан. Перейдите во вкладку Настройки.")

    # 1. Собираем список задач
    tasks_by_rubric = OrderedDict()
    for rub, subs in struct.items():
        if target_rubric and rub != target_rubric:
            continue
        existing_subnames = [s for s in subs.keys() if not _is_diffuse(s)]
        diffuse_queries = []
        for s, qs in subs.items():
            if _is_diffuse(s):
                diffuse_queries.extend(qs)

        if diffuse_queries:
            tasks_by_rubric[rub] = {
                "existing_subs": existing_subnames,
                "queries": list(dict.fromkeys(diffuse_queries)),
                "rows": len(diffuse_queries),     # строк с учётом одноимённых видео
            }

    total_queries = sum(len(t["queries"]) for t in tasks_by_rubric.values())
    if total_queries == 0:
        return struct, "Нет запросов в группе «разное» для разбора."

    # Разбиваем запросы на батчи
    batch_size = _safe_batch_size(batch_size)
    batches = []
    for rub, t in tasks_by_rubric.items():
        qs = t["queries"]
        for i in range(0, len(qs), batch_size):
            chunk = qs[i:i + batch_size]
            batches.append((rub, t["existing_subs"], chunk))

    total_batches = len(batches)
    processed_queries = 0
    start_time = time.time()
    assignments_by_rubric = OrderedDict()
    failed_batches = 0
    batch_errors = []

    def process_batch(rub, existing_subs, chunk):
        if cancel_event and cancel_event.is_set():
            return rub, []

        prompt = f"""Ты эксперт по семантической классификации видео-контента.
Основная рубрика: "{rub}".
Уже существующие подрубрики: {json.dumps(existing_subs, ensure_ascii=False)}.

Распредели каждый из следующих {len(chunk)} поисковых запросов:
- Либо в одну из существующих подрубрик (если точно подходит).
- Либо предложи краткое, информативное НОВОЕ название подрубрики (2-3 слова на русском языке), объединяющее близкие запросы.

Список запросов:
{json.dumps(chunk, ensure_ascii=False, indent=1)}

Ответь ИСКЛЮЧИТЕЛЬНО в формате JSON следующей структуры:
{{
  "results": [
    {{"query": "текст запроса", "subrubric": "Название подрубрики"}}
  ]
}}"""
        messages = [
            {"role": "system", "content": "You are an SEO & video taxonomy classification assistant. Always respond with pure JSON only."},
            {"role": "user", "content": prompt}
        ]

        raw_resp = call_llm_chat(messages, provider, api_key, model, timeout=75,
                                 cancel_event=cancel_event)
        items = _extract_items(raw_resp)
        if not items:
            raise ValueError("модель вернула ответ без распознаваемого JSON")
        return rub, items

    cancelled = False
    with ThreadPoolExecutor(max_workers=_safe_threads(num_threads)) as executor:
        futures = {executor.submit(process_batch, rub, subs, chunk): len(chunk) for (rub, subs, chunk) in batches}

        for fut in as_completed(futures):
            if cancel_event and cancel_event.is_set():
                cancelled = True
                break
            chunk_len = futures[fut]
            try:
                rub, items = fut.result()
                if rub not in assignments_by_rubric:
                    assignments_by_rubric[rub] = {}
                for it in items:
                    q = _pick(it, "query", "запрос", "q", "text")
                    sub = _pick(it, "subrubric", "подрубрика", "sub", "category", "group")
                    if q and sub:
                        assignments_by_rubric[rub][q] = sub
                        assignments_by_rubric[rub].setdefault(_norm_key(q), sub)
            except Exception as e:
                # не глотаем ошибку: в --windowed exe stderr никуда не идёт,
                # поэтому копим и отдаём в интерфейс в итоговом сообщении
                failed_batches += 1
                err_text = str(e)[:120]
                if err_text not in batch_errors:
                    batch_errors.append(err_text)

            processed_queries += chunk_len
            elapsed = time.time() - start_time
            speed = processed_queries / elapsed if elapsed > 0 else 1.0
            remaining_q = max(0, total_queries - processed_queries)
            eta_seconds = int(remaining_q / speed) if speed > 0 else 0

            if progress_callback:
                pct = int((processed_queries / total_queries) * 100)
                msg = f"Разобрано {processed_queries}/{total_queries} запросов ({pct}%). Оставшееся время: ~{eta_seconds} сек."
                progress_callback(processed_queries, total_queries, elapsed, eta_seconds, msg)

    # Отмена: НЕ применяем частичный результат — раньше половина структуры
    # перестраивалась, а интерфейс рапортовал «✅ Разбор успешно завершен!»
    if cancelled:
        return struct, ("Разбор остановлен пользователем — изменения НЕ применены "
                        f"(успели обработать {processed_queries} из {total_queries} запросов).")

    # 3. Применяем результаты к struct
    new_struct = OrderedDict()
    moved = 0
    for rub, subs in struct.items():
        # Рубрики, которые пользователь не выбирал, копируем как есть.
        # Раньше цикл шёл по всем рубрикам без оглядки на target_rubric, и в
        # нетронутых рубриках подрубрики «Другое»/«прочее»/«разное (2)» молча
        # сливались в одну и переименовывались в «разное».
        if rub not in tasks_by_rubric:
            new_struct[rub] = OrderedDict((s, list(qs)) for s, qs in subs.items())
            continue

        reassigned = assignments_by_rubric.get(rub, {})
        new_subs = OrderedDict()

        # Сначала сохраняем все обычные подрубрики
        for s, qs in subs.items():
            if not _is_diffuse(s):
                new_subs[s] = list(qs)

        # Переносим запросы из "разного" (тот же признак, что и при сборе задач)
        leftover_diffuse = []
        for s, qs in subs.items():
            if _is_diffuse(s):
                for q in qs:
                    target_sub = reassigned.get(q) or reassigned.get(_norm_key(q))
                    # Модель вполне может вернуть «разное» как цель — тогда запрос
                    # никуда не переезжает и должен остаться в остатке. Раньше он
                    # попадал в new_subs["разное"], а строкой ниже затирался.
                    if target_sub and not _is_diffuse(target_sub):
                        if target_sub not in new_subs:
                            new_subs[target_sub] = []
                        # v1.17.3: переносим КАЖДУЮ строку. Раньше проверка
                        # «q not in new_subs[target_sub]» возвращала в «разное»
                        # все одноимённые видео, кроме первого (режим «оставлять
                        # дубликаты»: один заголовок у нескольких URL), и
                        # заодно давала квадратичную сложность на больших
                        # подрубриках (поиск по списку внутри цикла).
                        new_subs[target_sub].append(q)
                        moved += 1
                    else:
                        leftover_diffuse.append(q)

        if leftover_diffuse:
            # setdefault + extend вместо присваивания — иначе уже положенные сюда
            # запросы пропадали из структуры совсем
            new_subs.setdefault("разное", []).extend(leftover_diffuse)

        new_struct[rub] = new_subs

    # moved считаем по РЕАЛЬНО применённым переносам, а не по ключам, которые
    # вернула модель: она могла изменить регистр или обрезать пробелы — тогда не
    # совпало бы ничего, а отчёт всё равно рапортовал бы об успехе
    total_rows = sum(t.get("rows", len(t["queries"])) for t in tasks_by_rubric.values())
    left = max(0, total_rows - moved)
    msg = f"Разобрано и перераспределено: {moved} из {total_rows} запросов."
    if left:
        msg += f" Осталось в «разном»: {left}."
    if failed_batches:
        msg += (f"\n\nВнимание: {failed_batches} из {total_batches} пакетов не удалось обработать "
                f"(их запросы остались в «разном»). Причины: {'; '.join(batch_errors[:3])}."
                f"\nЧасто помогает: уменьшить размер пакета, сменить модель или повторить запуск "
                f"(у бесплатных моделей бывают лимиты).")
    return new_struct, msg


# =====================================================================
#  СЦЕНАРИЙ Б: Генератор RegEx-правил (AI Rule Builder)
# =====================================================================
def run_ai_regex_generator(subcategory_name, sample_queries, provider="openrouter", api_key="", model=""):
    """
    Анализирует 20-50 примеров запросов из выбранной подрубрики и генерирует
    оптимальное Python регулярное выражение для group_queries.py (RULES / SUBRULES).
    """
    if not api_key:
        raise ValueError("API-ключ ИИ не задан. Перейдите во вкладку Настройки.")

    samples = sample_queries[:45]
    prompt = f"""Ты опытный Python-разработчик и SEO-специалист.
Сформируй ОДНО компактное, чистое и высокоточное регулярное выражение (RegEx для re.search в Python) для отлова поисковых запросов по теме: "{subcategory_name}".

Примеры запросов из этой темы:
{json.dumps(samples, ensure_ascii=False, indent=1)}

Требования к RegEx:
1. Используй основы слов (стеммы) и границы слов `\\b` (например: `\\bсамокат[аыуео]|\\bгироскутер|моноколес`).
2. Не должно быть ложных срабатываний на посторонние слова.
3. Ответь ИСКЛЮЧИТЕЛЬНО в формате JSON:
{{
  "rule_name": "{subcategory_name}",
  "pattern": "сгенерированный_шаблон_regex",
  "explanation": "Краткое пояснение (1-2 предложения), какие ключевые корни охвачены"
}}"""

    messages = [
        {"role": "system", "content": "You are a Python Regex and NLP expert. Respond with valid JSON only."},
        {"role": "user", "content": prompt}
    ]

    raw_resp = call_llm_chat(messages, provider, api_key, model, timeout=40)
    # Раньше здесь был голый json.loads: ответ текстом давал пользователю сырое
    # «Expecting value: line 1 column 1», а ответ массивом — AttributeError
    # строкой ниже. Разбираем так же терпимо, как в остальных сценариях.
    parsed = None
    try:
        cand = json.loads(_clean_json_response(raw_resp))
        if isinstance(cand, dict):
            parsed = cand
    except Exception:
        pass
    if parsed is None:
        items = _extract_items(raw_resp, list_keys=("rules", "results", "data", "items"))
        parsed = next((it for it in items if isinstance(it, dict) and it.get("pattern")), None)
    if not isinstance(parsed, dict):
        raise ValueError("Модель вернула ответ без распознаваемого JSON. "
                         "Повторите попытку или смените модель.")

    pattern = (parsed.get("pattern") or "").strip()
    # Пустой шаблон компилируется без ошибки и совпадает СО ВСЕМ: функция
    # рапортовала «точность 100%», а такое правило утащило бы к себе всю выдачу.
    if not pattern:
        raise ValueError("Модель не вернула regex-шаблон. Повторите попытку или смените модель.")
    rule_name = parsed.get("rule_name", subcategory_name)
    explanation = parsed.get("explanation", "")

    # Тестируем регулярку на примерах
    matched_count = 0
    try:
        rx = re.compile(pattern, re.IGNORECASE)
        matched_count = sum(1 for q in samples if rx.search(q))
    except Exception as e:
        raise ValueError(f"Сгенерирован некорректный RegEx синтаксис: {e}")

    return {
        "rule_name": rule_name,
        "pattern": pattern,
        "explanation": explanation,
        "matched_count": matched_count,
        "total_samples": len(samples),
        "accuracy_pct": int((matched_count / len(samples)) * 100) if samples else 100
    }


# =====================================================================
#  СЦЕНАРИЙ В: Разметка видео-интентов (Video Intent Classifier)
# =====================================================================
def _normalize_intent(value):
    """Приводит ответ модели к одной из категорий INTENT_CATEGORIES.
    Раньше INTENT_CATEGORIES был объявлен и нигде не использовался, а в колонку
    «Интент» попадало любое название, которое придумала модель."""
    v = (value or "").strip()
    if not v:
        return "Другое / Общее"
    for cat in INTENT_CATEGORIES:
        if v.lower() == cat.lower():
            return cat
    # мягкое сопоставление по ключевому слову до разделителя
    head = re.split(r"[/(]", v)[0].strip().lower()
    for cat in INTENT_CATEGORIES:
        if head and head in cat.lower():
            return cat
    return "Другое / Общее"


def run_ai_intent_tagging(
    queries,
    provider="openrouter",
    api_key="",
    model="",
    num_threads=2,
    batch_size=50,
    progress_callback=None,
    cancel_event=None
):
    """
    Размечает список поисковых запросов по интентам (How-to, Обзор, Геймплей, Шоу, Справка, Покупка)
    в 1-2 потока с расчетом прогресса и оставшегося времени (ETA).
    """
    if not api_key:
        raise ValueError("API-ключ ИИ не задан. Перейдите во вкладку Настройки.")

    total_queries = len(queries)
    if total_queries == 0:
        return {}, "Список запросов пуст."

    batch_size = _safe_batch_size(batch_size)
    batches = [queries[i:i + batch_size] for i in range(0, total_queries, batch_size)]
    processed_count = 0
    start_time = time.time()
    intent_map = {}
    # Ключи возвращаемого словаря должны быть НАШИМИ текстами запросов — их ждёт
    # и .get(q), и .map() при выгрузке. Модель же возвращает запрос с другим
    # регистром, «е» вместо «ё» или без кавычек-ёлочек, поэтому её ответ
    # приводим обратно к нашему тексту через нормализованный индекс.
    own_by_norm = {}
    for _q in queries:
        own_by_norm.setdefault(_norm_key(_q), _q)

    def process_chunk(chunk):
        if cancel_event and cancel_event.is_set():
            return []

        prompt = f"""Классифицируй каждый из {len(chunk)} поисковых запросов по типу намерения (Видео-Интент).
Допустимые категории интента:
- "How-To / Обучение" (рецепты, ремонт, как сделать, инструкции, сборка)
- "Обзор / Тест / Сравнение" (обзоры, сравнения, отзывы, тесты)
- "Геймплей / Летсплей" (прохождение игр, стримы, моды, нарезки)
- "Шоу / Развлечения / Юмор" (сериалы, мультики, клипы, стендап, шоу)
- "Справка / Факт / Новости" (что такое, почему, факты, новости, биографии)
- "Коммерческий / Покупка" (цена, где купить, каталог, маркетплейсы)
- "Другое / Общее"

Запросы:
{json.dumps(chunk, ensure_ascii=False, indent=1)}

Ответь ИСКЛЮЧИТЕЛЬНО в формате JSON:
{{
  "intents": [
    {{"query": "текст запроса", "intent": "Категория интента"}}
  ]
}}"""
        messages = [
            {"role": "system", "content": "You are a search intent classification model. Return valid JSON only."},
            {"role": "user", "content": prompt}
        ]

        raw_resp = call_llm_chat(messages, provider, api_key, model, timeout=75,
                                 cancel_event=cancel_event)
        # Тот же терпимый разбор, что и в разборе «Разного»: раньше здесь был
        # голый json.loads + .get("intents"), и ответ голым массивом или с текстом
        # вокруг JSON терял ВЕСЬ пакет
        items = _extract_items(raw_resp, list_keys=("intents", "results", "data", "items", "output"))
        if not items:
            raise ValueError("модель вернула ответ без распознаваемого JSON")
        return items

    cancelled = False
    failed_batches = 0
    batch_errors = []
    total_batches = len(batches)
    with ThreadPoolExecutor(max_workers=_safe_threads(num_threads)) as executor:
        futures = {executor.submit(process_chunk, ch): len(ch) for ch in batches}

        for fut in as_completed(futures):
            if cancel_event and cancel_event.is_set():
                cancelled = True
                break
            chunk_len = futures[fut]
            try:
                items = fut.result()
                for it in items:
                    q = (_pick(it, "query", "запрос", "q", "text") or "").strip()
                    intent = (_pick(it, "intent", "интент", "category", "категория") or "").strip()
                    if q:
                        # Сверяем с нашим списком: раньше в колонку попадало любое
                        # придуманное моделью название, и группировка по интенту ломалась
                        intent_map[own_by_norm.get(_norm_key(q), q)] = _normalize_intent(intent)
            except Exception as e:
                # НЕ печатаем в stderr: в собранном --windowed exe его просто нет,
                # и провалившиеся пакеты исчезали бесследно при зелёном «завершено»
                failed_batches += 1
                err_text = str(e)[:120]
                if err_text not in batch_errors:
                    batch_errors.append(err_text)

            processed_count += chunk_len
            elapsed = time.time() - start_time
            speed = processed_count / elapsed if elapsed > 0 else 1.0
            remaining_q = max(0, total_queries - processed_count)
            eta_seconds = int(remaining_q / speed) if speed > 0 else 0

            if progress_callback:
                pct = int((processed_count / total_queries) * 100)
                msg = f"Размечено интентов: {processed_count}/{total_queries} ({pct}%). Оставшееся время: ~{eta_seconds} сек."
                progress_callback(processed_count, total_queries, elapsed, eta_seconds, msg)

    if cancelled:
        return intent_map, (f"Разметка остановлена пользователем. "
                            f"Успели разметить: {len(intent_map)} из {total_queries}.")

    msg = f"Успешно размечено {len(intent_map)} из {total_queries} запросов."
    if failed_batches:
        msg += (f"\n\nВнимание: {failed_batches} из {total_batches} пакетов не удалось обработать "
                f"(их запросы остались без интента). Причины: {'; '.join(batch_errors[:3])}."
                f"\nЧасто помогает: сменить модель или повторить запуск "
                f"(у бесплатных моделей бывают лимиты).")
    return intent_map, msg
