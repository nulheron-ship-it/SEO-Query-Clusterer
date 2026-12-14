# -*- coding: utf-8 -*-
"""Headless cross-platform regression tests for SEO-Query-Clusterer core modules."""

import ast
import datetime
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import ai_engine as AI
import group_queries as G
import search_console as SC
import webmaster_index as WM


def test_normalize_basic():
    assert G.normalize("  Ёжик и Борщ (2024)!!  ") == "ежик и борщ 2024"
    assert G.normalize("") == ""
    assert G.normalize("   \t\n  ") == ""


def test_cluster_queries_headless(monkeypatch):
    monkeypatch.setattr(G, "USE_EMBEDDINGS", False)
    queries = [
        "рецепт борща классический",
        "как приготовить салат оливье",
        "шарлотка с яблоками в духовке",
        "блины на молоке рецепт",
        "скачать майнкрафт бесплатно",
        "роблокс коды на вещи",
        "прохождение ведьмак 3",
        "замена масла в двигателе лада веста",
        "ремонт бампера своими руками",
        "смотреть сериал кухня онлайн",
        "лучшие комедии 2024 года",
        "тренировка спины дома без гантелей",
        "упражнения для осанки",
        "как настроить роутер tp link",
        "обзор нового смартфона",
    ]
    df_in = pd.DataFrame({"query": queries})
    out, summ = G.cluster_queries(df_in)

    assert len(out) == len(queries)
    for col in ("Запрос", "Основная рубрика", "Подрубрика"):
        assert col in out.columns
    assert out["Основная рубрика"].nunique() >= 5
    assert len(summ) >= 5


def test_compute_topic_markers_thresholds_and_numbering():
    texts = [
        "рецепт борща с мясом",
        "вкусный рецепт супа",
        "рецепт салата оливье",
        "рецепт пирога с яблоками",
        "борщ домашний пошагово",
        "майнкрафт выживание на острове",
        "майнкрафт моды на оружие",
        "майнкрафт сервера без доната",
        "роблокс коды на робуксы",
    ]
    rubrics = [
        "Рецепты и кулинария",
        "Рецепты и кулинария",
        "Рецепты и кулинария",
        "Рецепты и кулинария",
        "Рецепты и кулинария",
        "Игры",
        "Игры",
        "Игры",
        "Игры",
    ]
    subrubrics = [
        "супы",
        "супы",
        "салаты",
        "выпечка",
        "супы",
        "майнкрафт",
        "майнкрафт",
        "майнкрафт",
        "роблокс",
    ]

    res = G.compute_topic_markers(
        texts,
        rubrics,
        subrubrics,
        top_n=5,
        sub_top_n=5,
        subtopic_max=5,
        min_df=2,
    )
    assert res["n_videos"] == len(texts)
    assert res["morph"] == "pymorphy3"
    rub_df = res["rubrics"]
    assert not rub_df.empty
    assert "№ в списке рубрики" in rub_df.columns

    for _, grp in rub_df.groupby("Рубрика"):
        nums = grp["№ в списке рубрики"].tolist()
        assert nums == list(range(1, len(nums) + 1))


def test_sanitize_for_excel_strips_control_chars():
    df = pd.DataFrame({
        "Запрос": ["нормальный\x00 текст\x0b", "чистый запрос", None],
        "Просмотры": [100, 200, 300],
    })
    cleaned = G.sanitize_for_excel(df)
    assert cleaned.loc[0, "Запрос"] == "нормальный текст"
    assert cleaned.loc[1, "Запрос"] == "чистый запрос"
    assert pd.isna(cleaned.loc[2, "Запрос"])
    assert cleaned["Просмотры"].tolist() == [100, 200, 300]


def test_save_outputs_creates_valid_xlsx_and_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "USE_EMBEDDINGS", False)
    df_in = pd.DataFrame({
        "query": [
            "рецепт борща",
            "рецепт блинов",
            "майнкрафт скачать",
            "замена масла",
        ]
    })
    out, summ = G.cluster_queries(df_in)
    xlsx_path = tmp_path / "result.xlsx"
    csv_path = tmp_path / "result.csv"

    G.save_outputs(out, summ, xlsx_path=str(xlsx_path), csv_path=str(csv_path))

    assert xlsx_path.exists()
    assert csv_path.exists()
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    assert "Запросы" in wb.sheetnames
    assert "Структура" in wb.sheetnames
    wb.close()


def test_webmaster_index_normalization_and_roundtrip(tmp_path):
    assert WM.normalize_url("https://Example.COM/video/123?sort=top#part") == "https://example.com/video/123/"
    assert WM.normalize_url("nan") is None
    assert WM.normalize_url("") is None
    assert WM.parse_last_access("14.12.2026") == datetime.date(2026, 12, 14)
    assert WM.parse_last_access("bad-date") is None

    archive = tmp_path / "webmaster_dump.csv"
    archive.write_text(
        "\ufeffurl,status,lastAccess,httpCode\n"
        "https://example.com/a?x=1,SEARCHABLE,14.12.2026,200\n"
        "https://example.com/b,DUPLICATE,10.12.2026,200\n",
        encoding="utf-8",
    )

    index, stats = WM.build_index_from_archive(str(archive))
    assert stats["urls"] == 2
    assert stats["searchable"] == 1
    assert index["https://example.com/a/"]["status"] == "SEARCHABLE"

    cache_csv = tmp_path / "wm_cache.csv"
    cache_meta = tmp_path / "wm_cache.meta.json"
    WM.save_cache(index, str(archive), cache_file=str(cache_csv), meta_file=str(cache_meta))
    assert WM.cache_is_fresh(str(archive), cache_file=str(cache_csv), meta_file=str(cache_meta))

    loaded, loaded_stats = WM.load_cache(cache_file=str(cache_csv))
    assert loaded_stats["urls"] == 2
    assert loaded["https://example.com/a/"]["last_access"] == datetime.date(2026, 12, 14)


def test_search_console_attach_and_visibility():
    assert SC.norm_query("  Ёлка   Новогодняя ") == "елка новогодняя"

    sc_df = pd.DataFrame({
        "query_norm": ["рецепт борща", "рецепт борща", "майнкрафт"],
        "Google: показы": [100, 300, 50],
        "Google: клики": [10, 20, 5],
        "Google: позиция": [10.0, 2.0, 8.0],
    })
    collapsed = SC._collapse_duplicate_queries(sc_df)
    assert len(collapsed) == 2
    borsch = collapsed.set_index("query_norm").loc["рецепт борща"]
    assert borsch["Google: показы"] == 400
    assert borsch["Google: клики"] == 30
    assert borsch["Google: позиция"] == pytest.approx(4.0)

    out_df = pd.DataFrame({
        "Запрос": ["Рецепт борща", "Майнкрафт", "Неизвестный запрос"],
        "Основная рубрика": ["Рецепты", "Игры", "Другое"],
        "Подрубрика": ["супы", "песочницы", "разное"],
    })
    attached, stats = SC.attach(out_df, {"Google": sc_df})
    assert stats["Google"]["совпало_с_вашими"] == 2
    vis = SC.visibility_summary(attached)
    assert vis is not None
    assert "Google: средняя позиция" in vis.columns


def test_ai_engine_helpers():
    assert AI._safe_threads("invalid", cap=2, default=2) == 2
    assert AI._safe_threads(10, cap=2, default=2) == 2
    assert AI._safe_batch_size("bad", default=40) == 40
    assert AI._safe_batch_size(5, default=40) == 5

    raw = '```json\n{"results": [{"query": "test", "subrubric": "sub"}]}\n```'
    items = AI._extract_items(raw)
    assert items == [{"query": "test", "subrubric": "sub"}]

    assert AI._is_diffuse("разное")
    assert not AI._is_diffuse("рецепты супов")
    assert AI._normalize_intent("Обзор / Тест / Сравнение") == "Обзор / Тест / Сравнение"


def test_source_has_no_legacy_branding_and_valid_version():
    forbidden = "ru" + "tube"
    for name in ("gui_clusterer.py", "group_queries.py", "ai_engine.py", "search_console.py", "webmaster_index.py"):
        content = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert forbidden not in content.lower(), f"Unexpected brand mention in {name}"

    gui_ast = ast.parse((REPO_ROOT / "gui_clusterer.py").read_text(encoding="utf-8"))
    version_val = None
    for node in gui_ast.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "VERSION":
                    version_val = ast.literal_eval(node.value)
    assert isinstance(version_val, str) and len(version_val.split(".")) == 3


def test_english_profile_clustering(monkeypatch):
    monkeypatch.setattr(G, "USE_EMBEDDINGS", False)
    monkeypatch.setattr(G, "PROFILE", "en")
    queries = [
        "python seo automation tutorial",
        "google search console api python",
        "easy chocolate cake recipe",
        "creamy tomato soup recipe",
        "minecraft survival base guide",
        "toyota camry oil change interval",
        "index fund etf investing strategy",
        "home strength workout plan",
    ]
    out, summ = G.cluster_queries(pd.DataFrame({"query": queries}))
    assert len(out) == len(queries)
    rubrics = set(out["Основная рубрика"])
    assert "Tech, Software & AI" in rubrics
    assert "Recipes & Cooking" in rubrics
    assert "Gaming" in rubrics
    assert "Auto & Repair" in rubrics
    assert "Finance, Crypto & Business" in rubrics
    assert "Health, Fitness & Wellness" in rubrics
    assert len(summ) >= 6


def test_cli_main_en_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(G, "PROFILE", "queries")
    monkeypatch.setattr(G, "USE_EMBEDDINGS", True)
    in_csv = tmp_path / "en_queries.csv"
    out_xlsx = tmp_path / "en_out.xlsx"
    out_csv = tmp_path / "en_out.csv"
    in_csv.write_text(
        "python keyword clustering\n"
        "homemade sourdough bread recipe\n"
        "minecraft mods shaders install\n",
        encoding="utf-8",
    )

    G.main([
        "--input", str(in_csv),
        "--output-xlsx", str(out_xlsx),
        "--output-csv", str(out_csv),
        "--profile", "en",
        "--no-embeddings",
    ])
    assert out_xlsx.exists()
    assert out_csv.exists()
    wb = openpyxl.load_workbook(out_xlsx, read_only=True)
    assert "Запросы" in wb.sheetnames
    wb.close()
