# -*- coding: utf-8 -*-
"""
Одноразовая подготовка ОФЛАЙН-модели эмбеддингов (без torch) для смысловой
кластеризации. Запустите ОДИН раз на машине с интернетом:

    pip install model2vec
    python make_embed_model.py

Скрипт скачает готовую (предварительно дистиллированную) модель model2vec и
сохранит её в папку ./embed_model. После этого group_queries.py и GUI будут
брать её локально — интернет больше не нужен, и её можно положить в .exe.

Если предпочитаете именно rubert-tiny2 — раскомментируйте блок distill ниже
(для него нужен `pip install "model2vec[distill]"`, он временно подтянет torch
на этапе дистилляции; готовая модель потом работает без torch).
"""
import sys

OUT_DIR = "embed_model"
PRETRAINED = "minishlab/potion-multilingual-128M"   # многоязычная, без torch


def main():
    try:
        from model2vec import StaticModel
    except Exception:
        print("Сначала установите model2vec:  pip install model2vec")
        sys.exit(1)

    print(f"Скачиваю готовую модель {PRETRAINED} ...")
    try:
        m = StaticModel.from_pretrained(PRETRAINED)
        m.save_pretrained(OUT_DIR)
        print(f"Готово. Модель сохранена в ./{OUT_DIR} — теперь работает офлайн.")
        return
    except Exception as e:
        print(f"Не удалось скачать готовую модель: {e}")

    # --- ВАРИАНТ Б: дистилляция rubert-tiny2 (нужен model2vec[distill]) ---
    # from model2vec.distill import distill
    # print("Дистиллирую cointegrated/rubert-tiny2 ...")
    # m = distill(model_name="cointegrated/rubert-tiny2", pca_dims=256)
    # m.save_pretrained(OUT_DIR)
    # print(f"Готово: ./{OUT_DIR}")


if __name__ == "__main__":
    main()
