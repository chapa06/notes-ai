"""
Контрастивное дообучение (MultipleNegativesRankingLoss / InfoNCE) bi-encoder модели
intfloat/multilingual-e5-base для категоризации голосовых заметок БЕЗ хардкодных CATEGORY_HINTS.

Запуск (из папки telegram-bot/):
  python finetune_e5.py
  python finetune_e5.py --epochs 5 --batch-size 16 --eval-file eval_notes.json

Зависимости: уже установленные torch + transformers (sentence-transformers не нужен).
После обучения сохраняет чекпоинт в telegram-bot/models/e5-notes-ft —
nlp_service.py подхватывает его автоматически, если NLP_EMBED_MODEL не задан явно.
"""
import argparse
import json
import logging
import math
import random
from pathlib import Path
from typing import Optional

import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModel, AutoTokenizer, get_cosine_schedule_with_warmup

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_BASE_MODEL = "intfloat/multilingual-e5-base"
DEFAULT_TRAIN_FILE = SCRIPT_DIR / "train_data.json"
DEFAULT_EVAL_FILE = SCRIPT_DIR / "eval_notes.json"
DEFAULT_OUTPUT_DIR = SCRIPT_DIR / "models" / "e5-notes-ft"


def set_seed(seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def get_device() -> torch.device:
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def is_e5_model(name: str) -> bool:
    return "e5" in name.lower() or "notes-ft" in name.lower()


def format_query(text: str, use_e5_prefixes: bool) -> str:
    clean = text.strip()
    return f"query: {clean}" if use_e5_prefixes else clean


def format_category(category: str, use_e5_prefixes: bool) -> str:
    clean = category.strip()
    return f"passage: Категория заметок: {clean}" if use_e5_prefixes else clean


def mean_pool_and_normalize(last_hidden_state: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
    mask = attention_mask.unsqueeze(-1).expand(last_hidden_state.size()).float()
    summed = torch.sum(last_hidden_state * mask, dim=1)
    counts = torch.clamp(mask.sum(dim=1), min=1e-9)
    return F.normalize(summed / counts, p=2, dim=1)


def encode_texts(
    model: AutoModel,
    tokenizer: AutoTokenizer,
    texts: list[str],
    device: torch.device,
    max_length: int = 256,
    batch_size: int = 32,
) -> torch.Tensor:
    all_vecs = []
    for i in range(0, len(texts), batch_size):
        chunk = texts[i : i + batch_size]
        encoded = tokenizer(
            chunk,
            padding=True,
            truncation=True,
            max_length=max_length,
            return_tensors="pt",
        ).to(device)
        output = model(**encoded)
        vecs = mean_pool_and_normalize(output.last_hidden_state, encoded["attention_mask"])
        all_vecs.append(vecs.detach().cpu())
    return torch.cat(all_vecs, dim=0)


class NoteCategoryDataset(Dataset):
    def __init__(self, items: list[dict], use_e5_prefixes: bool):
        self.items = items
        self.use_e5_prefixes = use_e5_prefixes

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, idx: int) -> tuple[str, str, str]:
        row = self.items[idx]
        cat = row["category"].strip()
        return (
            format_query(row["text"], self.use_e5_prefixes),
            format_category(cat, self.use_e5_prefixes),
            cat,
        )


def compute_macro_f1(y_true: list[str], y_pred: list[Optional[str]], labels: list[str]) -> float:
    f1_scores = []
    for label in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred) if t == label and p == label)
        fp = sum(1 for t, p in zip(y_true, y_pred) if t != label and p == label)
        fn = sum(1 for t, p in zip(y_true, y_pred) if t == label and p != label)
        denom = 2 * tp + fp + fn
        f1_scores.append((2 * tp / denom) if denom > 0 else 0.0)
    return sum(f1_scores) / len(f1_scores) if f1_scores else 0.0


@torch.inference_mode()
def evaluate(
    model: AutoModel,
    tokenizer: AutoTokenizer,
    eval_items: list[dict],
    device: torch.device,
    use_e5_prefixes: bool,
    threshold: Optional[float] = None,
) -> dict:
    model.eval()
    categories = sorted({row["category"].strip() for row in eval_items})
    queries = [format_query(row["text"], use_e5_prefixes) for row in eval_items]
    passages = [format_category(c, use_e5_prefixes) for c in categories]

    q_vecs = encode_texts(model, tokenizer, queries, device)
    c_vecs = encode_texts(model, tokenizer, passages, device)
    sim = torch.matmul(q_vecs, c_vecs.T)  # [N, C]

    y_true = [row["category"].strip() for row in eval_items]
    pos_scores = []
    neg_scores = []
    top3_hits = 0

    for i, true_cat in enumerate(y_true):
        true_idx = categories.index(true_cat)
        row_scores = sim[i]
        pos_scores.append(float(row_scores[true_idx].item()))
        for j in range(len(categories)):
            if j != true_idx:
                neg_scores.append(float(row_scores[j].item()))
        top_idxs = torch.topk(row_scores, k=min(3, len(categories))).indices.tolist()
        if true_idx in top_idxs:
            top3_hits += 1

    # Argmax metrics (no threshold)
    argmax_pred = [categories[int(torch.argmax(sim[i]).item())] for i in range(len(eval_items))]
    argmax_acc = sum(1 for t, p in zip(y_true, argmax_pred) if t == p) / len(y_true)
    argmax_f1 = compute_macro_f1(y_true, argmax_pred, categories)

    # Search best threshold for Macro-F1
    best_th = 0.75
    best_th_f1 = -1.0
    best_th_acc = 0.0
    min_s = float(sim.min().item())
    max_s = float(sim.max().item())
    for step in range(41):
        th = min_s + (max_s - min_s) * (step / 40.0)
        preds = []
        for i in range(len(eval_items)):
            idx = int(torch.argmax(sim[i]).item())
            score = float(sim[i, idx].item())
            preds.append(categories[idx] if score >= th else None)
        f1 = compute_macro_f1(y_true, preds, categories)
        acc = sum(1 for t, p in zip(y_true, preds) if t == p) / len(y_true)
        if f1 > best_th_f1:
            best_th_f1 = f1
            best_th_acc = acc
            best_th = th

    # Fixed threshold metrics if requested
    active_th = threshold if threshold is not None else best_th
    th_preds = []
    for i in range(len(eval_items)):
        idx = int(torch.argmax(sim[i]).item())
        score = float(sim[i, idx].item())
        th_preds.append(categories[idx] if score >= active_th else None)
    th_acc = sum(1 for t, p in zip(y_true, th_preds) if t == p) / len(y_true)
    th_f1 = compute_macro_f1(y_true, th_preds, categories)

    return {
        "n_eval": len(eval_items),
        "n_categories": len(categories),
        "argmax_acc": round(argmax_acc, 4),
        "argmax_macro_f1": round(argmax_f1, 4),
        "top3_acc": round(top3_hits / len(eval_items), 4),
        "mean_pos_score": round(sum(pos_scores) / len(pos_scores), 4),
        "mean_neg_score": round(sum(neg_scores) / len(neg_scores), 4),
        "threshold_used": round(active_th, 4),
        "threshold_acc": round(th_acc, 4),
        "threshold_macro_f1": round(th_f1, 4),
        "suggested_threshold": round(best_th, 4),
        "suggested_threshold_f1": round(best_th_f1, 4),
        "suggested_threshold_acc": round(best_th_acc, 4),
    }


def load_json_dataset(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        # Support wrapper formats like {"notes": [...]}
        for key in ("notes", "data", "items"):
            if key in raw and isinstance(raw[key], list):
                raw = raw[key]
                break
    items = []
    for row in raw:
        text = (row.get("text") or row.get("content") or "").strip()
        cat = (row.get("category") or row.get("label") or "").strip()
        if text and cat:
            items.append({"text": text, "category": cat})
    return items


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune E5 bi-encoder for Russian note categorization")
    parser.add_argument("--base-model", type=str, default=DEFAULT_BASE_MODEL)
    parser.add_argument("--train-file", type=Path, default=DEFAULT_TRAIN_FILE)
    parser.add_argument("--eval-file", type=Path, default=DEFAULT_EVAL_FILE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=12)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--temperature", type=float, default=0.05)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    set_seed(args.seed)
    device = get_device()
    use_e5_prefixes = is_e5_model(args.base_model)

    train_items = load_json_dataset(args.train_file)
    if args.eval_file and args.eval_file.exists():
        eval_items = load_json_dataset(args.eval_file)
    else:
        rng = random.Random(args.seed)
        shuffled = train_items[:]
        rng.shuffle(shuffled)
        split = max(1, int(len(shuffled) * 0.2))
        eval_items, train_items = shuffled[:split], shuffled[split:]
        logger.warning("eval_notes.json не найден — использую 20%% split из train_data.json (%d шт.)", len(eval_items))

    logger.info(
        "Устройство: %s | Train: %d | Eval: %d | Модель: %s",
        device, len(train_items), len(eval_items), args.base_model,
    )

    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModel.from_pretrained(args.base_model).to(device)

    logger.info("=== Оценка ДО дообучения (без CATEGORY_HINTS) ===")
    before = evaluate(model, tokenizer, eval_items, device, use_e5_prefixes, threshold=0.75)
    logger.info("ДО: %s", json.dumps(before, ensure_ascii=False))

    dataset = NoteCategoryDataset(train_items, use_e5_prefixes)
    loader = DataLoader(dataset, batch_size=args.batch_size, shuffle=True, drop_last=False)

    # All unique categories for full-contrastive InfoNCE (better than in-batch when batches have duplicate categories)
    all_categories = sorted({row["category"].strip() for row in train_items})
    all_cat_texts = [format_category(c, use_e5_prefixes) for c in all_categories]
    cat_to_idx = {c: i for i, c in enumerate(all_categories)}

    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    total_steps = max(1, len(loader) * args.epochs)
    warmup_steps = max(1, int(total_steps * 0.1))
    scheduler = get_cosine_schedule_with_warmup(optimizer, warmup_steps, total_steps)

    use_amp = device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    best_score = -1.0
    args.output_dir.mkdir(parents=True, exist_ok=True)

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0

        for queries, _passages, cat_names in loader:
            optimizer.zero_grad()

            with torch.amp.autocast("cuda", enabled=use_amp):
                q_enc = tokenizer(
                    list(queries), padding=True, truncation=True, max_length=args.max_length, return_tensors="pt"
                ).to(device)
                c_enc = tokenizer(
                    all_cat_texts, padding=True, truncation=True, max_length=64, return_tensors="pt"
                ).to(device)

                q_out = model(**q_enc)
                c_out = model(**c_enc)
                q_vec = mean_pool_and_normalize(q_out.last_hidden_state, q_enc["attention_mask"])
                c_vec = mean_pool_and_normalize(c_out.last_hidden_state, c_enc["attention_mask"])

                logits = torch.matmul(q_vec, c_vec.T) / args.temperature
                targets = torch.tensor([cat_to_idx[name] for name in cat_names], dtype=torch.long, device=device)
                loss = F.cross_entropy(logits, targets)

            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            scheduler.step()

            total_loss += float(loss.item())

        avg_loss = total_loss / max(1, len(loader))
        metrics = evaluate(model, tokenizer, eval_items, device, use_e5_prefixes)
        logger.info(
            "Эпоха %d/%d | loss=%.4f | argmax_acc=%.4f | macro_f1=%.4f | top3=%.4f | pos=%.3f neg=%.3f | best_th=%.3f",
            epoch, args.epochs, avg_loss,
            metrics["argmax_acc"], metrics["argmax_macro_f1"], metrics["top3_acc"],
            metrics["mean_pos_score"], metrics["mean_neg_score"], metrics["suggested_threshold"],
        )

        # Save best checkpoint by suggested-threshold Macro-F1 (tie-break by argmax Macro-F1)
        score = metrics["suggested_threshold_f1"] + 0.01 * metrics["argmax_macro_f1"]
        if score > best_score:
            best_score = score
            model.save_pretrained(args.output_dir)
            tokenizer.save_pretrained(args.output_dir)
            best_metrics = metrics
            logger.info("💾 Сохранён лучший чекпоинт в %s", args.output_dir)

    report = {
        "base_model": args.base_model,
        "output_dir": str(args.output_dir),
        "train_samples": len(train_items),
        "eval_samples": len(eval_items),
        "epochs": args.epochs,
        "temperature": args.temperature,
        "before_ft": before,
        "after_ft": best_metrics,
    }
    report_path = args.output_dir / "eval_after_ft.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== ИТОГ ДООБУЧЕНИЯ ===")
    print(f"ДО  (порог 0.75): Acc={before['threshold_acc']:.3f}, Macro-F1={before['threshold_macro_f1']:.3f}, Top-3={before['top3_acc']:.3f}")
    print(f"ПОСЛЕ (argmax):   Acc={best_metrics['argmax_acc']:.3f}, Macro-F1={best_metrics['argmax_macro_f1']:.3f}, Top-3={best_metrics['top3_acc']:.3f}")
    print(f"ПОСЛЕ (порог {best_metrics['suggested_threshold']:.2f}): Acc={best_metrics['suggested_threshold_acc']:.3f}, Macro-F1={best_metrics['suggested_threshold_f1']:.3f}")
    print(f"Косинус pos={best_metrics['mean_pos_score']:.3f} vs neg={best_metrics['mean_neg_score']:.3f}")
    print(f"\nМодель сохранена: {args.output_dir}")
    print(f"Добавь в .env при необходимости:")
    print(f"  NLP_EMBED_MODEL={args.output_dir.as_posix()}")
    print(f"  NLP_CATEGORY_THRESHOLD={best_metrics['suggested_threshold']:.2f}")


if __name__ == "__main__":
    main()
