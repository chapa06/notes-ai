# -*- coding: utf-8 -*-
"""
Скрипт честного замера метрик для Таблицы 3.1 курсового проекта.
Сравнивает:
  1) cointegrated/rubert-tiny2
  2) intfloat/multilingual-e5-base (без префиксов)
  3) intfloat/multilingual-e5-base (с префиксами query: / passage: Категория заметок:)

Запуск (из окружения проекта, где установлены torch и transformers):
  python eval_categorization.py
"""
import json
from collections import defaultdict
import numpy as np
import torch
from transformers import AutoTokenizer, AutoModel

DATASET_PATH = "eval_notes.json"
THRESHOLD = 0.75


def mean_pool(model_output, attention_mask):
    token_embeddings = model_output[0]
    mask = attention_mask.unsqueeze(-1).expand(token_embeddings.size()).float()
    return torch.sum(token_embeddings * mask, 1) / torch.clamp(mask.sum(1), min=1e-9)


@torch.no_grad()
def encode_texts(tokenizer, model, texts, device):
    encoded = tokenizer(texts, padding=True, truncation=True, max_length=256, return_tensors="pt").to(device)
    out = model(**encoded)
    emb = mean_pool(out, encoded["attention_mask"])
    emb = torch.nn.functional.normalize(emb, p=2, dim=1)
    return emb.cpu().numpy()


def compute_metrics(y_true, y_pred, top3_hits):
    n = len(y_true)
    accuracy = sum(t == p for t, p in zip(y_true, y_pred)) / n
    labels = sorted(set(y_true))
    f1s, precs, recs = [], [], []
    for lbl in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == lbl and p == lbl)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != lbl and p == lbl)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == lbl and p != lbl)
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        precs.append(prec)
        recs.append(rec)
        f1s.append(f1)
    return {
        "accuracy": round(accuracy, 3),
        "macro_precision": round(float(np.mean(precs)), 3),
        "macro_recall": round(float(np.mean(recs)), 3),
        "macro_f1": round(float(np.mean(f1s)), 3),
        "top3_accuracy": round(top3_hits / n, 3),
    }


def evaluate_config(name, model_id, data, categories, device, use_e5_prefixes=False, threshold=THRESHOLD):
    print(f"\nЗагрузка {model_id} ({name})...")
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModel.from_pretrained(model_id).to(device)
    model.eval()

    if use_e5_prefixes:
        cat_texts = [f"passage: Категория заметок: {c}" for c in categories]
        note_texts = [f"query: {row['text']}" for row in data]
    else:
        cat_texts = list(categories)
        note_texts = [row["text"] for row in data]

    cat_emb = encode_texts(tokenizer, model, cat_texts, device)
    note_emb = encode_texts(tokenizer, model, note_texts, device)
    sims = note_emb @ cat_emb.T  # косинусное сходство (векторы уже нормализованы)

    y_true, y_pred, top3_hits = [], [], 0
    for i, row in enumerate(data):
        order = np.argsort(-sims[i])
        best_idx = int(order[0])
        best_score = float(sims[i][best_idx])
        pred = categories[best_idx] if best_score >= threshold else "Без категории"
        top3 = [categories[int(j)] for j in order[:3]]
        y_true.append(row["label"])
        y_pred.append(pred)
        if row["label"] in top3:
            top3_hits += 1

    metrics = compute_metrics(y_true, y_pred, top3_hits)
    # Дополнительно без порога (forced top-1), чтобы видеть чистую способность ранжирования
    y_pred_top1 = [categories[int(np.argmax(sims[i]))] for i in range(len(data))]
    metrics_no_thr = compute_metrics(y_true, y_pred_top1, top3_hits)
    return {"name": name, "model_id": model_id, "threshold": threshold,
            "with_threshold": metrics, "without_threshold_top1": metrics_no_thr}


def main():
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    categories = sorted({row["label"] for row in data})
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Устройство: {device} | Заметок: {len(data)} | Категорий: {len(categories)}")

    configs = [
        ("rubert-tiny2 (базовый вариант)", "cointegrated/rubert-tiny2", False),
        ("multilingual-e5-base (без префиксов)", "intfloat/multilingual-e5-base", False),
        ("multilingual-e5-base (query/passage)", "intfloat/multilingual-e5-base", True),
    ]
    results = []
    for name, model_id, use_pref in configs:
        res = evaluate_config(name, model_id, data, categories, device, use_e5_prefixes=use_pref)
        results.append(res)

    print("\n=== РЕЗУЛЬТАТЫ ДЛЯ ТАБЛИЦЫ 3.1 (порог 0.75) ===")
    for r in results:
        m = r["with_threshold"]
        print(f"{r['name']:40s} | Acc={m['accuracy']:.3f} | Macro-F1={m['macro_f1']:.3f} | Top-3={m['top3_accuracy']:.3f}")

    print("\n=== СПРАВОЧНО (без порога, чистый argmax) ===")
    for r in results:
        m = r["without_threshold_top1"]
        print(f"{r['name']:40s} | Acc={m['accuracy']:.3f} | Macro-F1={m['macro_f1']:.3f} | Top-3={m['top3_accuracy']:.3f}")

    with open("eval_results.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("\nСохранено в eval_results.json")


if __name__ == "__main__":
    main()