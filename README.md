# SEO-Query-Clusterer

> Desktop tool (GUI + CLI) for two-level semantic clustering of search queries and video titles (`Category -> Subcategory -> Queries`), traffic/trend analytics, Excel reporting, Topic Markers (`pymorphy3`), Search Console / Webmaster integration, and optional AI assistance.

Настольная программа (GUI на CustomTkinter и консольный режим) для группировки семантического ядра и заголовков видео в двухуровневую структуру **рубрика → подрубрика → запросы**, с ручной правкой дерева, анализом трафика, выгрузкой отчётов в Excel и опциональным ИИ-помощником.

---

## Основные возможности

- **Двухуровневая кластеризация (`group_queries.py`)**:
  - верхний уровень (рубрики) по прозрачным и редактируемым правилам `RULES`;
  - нижний уровень (подрубрики) по правилам `SUBRULES` + автоматическая кластеризация остатка (TF-IDF + SVD + KMeans/MiniBatchKMeans с автоподбором числа кластеров или опциональными эмбеддингами `model2vec`);
  - два профиля правил: для поисковых запросов и для заголовков видео.
- **Интерактивный GUI (`gui_clusterer.py`)**:
  - загрузка `.xlsx`, `.xls`, `.csv`, `.txt` (включая таблицы с `url` и метриками по периодам);
  - дерево рубрик и подрубрик, перенос мышью (drag-and-drop), объединение, переименование, фильтр и откат изменений (**Undo**, до 20 шагов);
  - сохранение и загрузка сессии;
  - фильтры динамики трафика (выросшие, упавшие, с нуля, нулевые, без изменений).
- **Маркеры тематик**:
  - выделение наиболее характерных слов-маркеров рубрик и подрубрик с учётом морфологии (`pymorphy3`, при наличии словарей) и сквозной нумерацией.
- **Экспорт в Excel (`.xlsx`) и CSV**:
  - листы «Свод по рубрикам», «Структура», «Запросы» (с автоматическим разбиением при превышении лимита строк Excel), а также листы динамики, тем с нуля, диаграмм и рекомендаций по правилам.
- **Поисковые консоли и база индексации**:
  - подтягивание позиций, показов и кликов из **Яндекс.Вебмастера** и **Google Search Console** (подробная инструкция: [docs/SEARCH_CONSOLES.md](docs/SEARCH_CONSOLES.md));
  - потоковый разбор крупных выгрузок Яндекс.Вебмастера (`webmaster_index.py`) с компактным локальным кэшем.
- **ИИ-помощник (опционально, `ai_engine.py`)**:
  - поддержка **OpenRouter** и **NVIDIA NIM**;
  - разбор группы «разное», генерация RegEx-правил и разметка видео-интентов.

---

## Установка и быстрый старт

Требуется **Python 3.10+**.

```bash
git clone https://github.com/nulheron-ship-it/SEO-Query-Clusterer.git
cd SEO-Query-Clusterer
pip install -r requirements.txt
```

Запуск графического интерфейса:

```bash
python gui_clusterer.py
```

На Windows также можно использовать `run_without_exe.bat`.

Консольный режим (кластеризация файла `Запросы_кластера.csv` рядом со скриптом):

```bash
python group_queries.py
```

---

## Опциональные компоненты (не включены в репозиторий)

### 1. Офлайн-модель эмбеддингов (`model2vec`)

Тяжёлые веса модели (~500 МБ) **не хранятся в этом репозитории**. По умолчанию программа отлично работает локально на базе TF-IDF + SVD. Если нужна смысловая кластеризация на базе `model2vec`:

```bash
pip install model2vec
python make_embed_model.py
```

Скрипт скачает модель `minishlab/potion-multilingual-128M` в локальную папку `./embed_model` (игнорируется Git).

### 2. Сборка `.exe` для Windows

```bat
pip install pyinstaller
build_gui.bat
```

По умолчанию `build_gui.bat` собирает компактную версию в `dist\SEO_Query_Clusterer\SEO_Query_Clusterer.exe` **без тяжёлой модели**. Чтобы включить локальную папку `embed_model` в сборку, запустите `build_gui.bat --with-model`.

---

## Конфигурация и безопасность данных

- Настройки и кэши создаются **строго рядом с программой** (не в `AppData`):
  - `ai_config.json` — ключи OpenRouter / NVIDIA NIM (шаблон: [ai_config.example.json](ai_config.example.json));
  - `search_console_config.json` — OAuth-токены Яндекс.Вебмастера и Google Search Console;
  - `webmaster_index_config.json`, `sc_cache/`, `wm_cache/` — настройки и кэши индексации.
- Все перечисленные файлы и папки добавлены в `.gitignore` и никогда не включаются в сборку `.exe`.

---

## Автор и лицензия

Разработчик: **Pavel Rylou**  
Лицензия: [MIT](LICENSE)
