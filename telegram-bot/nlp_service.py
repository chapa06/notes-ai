"""
Локальный FastAPI NLP-сервис для анализа заметок:
- категории: дообученная e5-notes-ft (или intfloat/multilingual-e5-base) с mean pooling и косинусным сходством
- название (topic) и краткое содержание (summary):
  - заметки короче MIN_SUMMARY_CHARS (150): очищенный текст без вызова LLM
  - длинные заметки: Ollama (по умолчанию, NLP_SUMMARY_BACKEND=ollama) с ленивым fallback на ruT5
Запуск: uvicorn nlp_service:app --host 127.0.0.1 --port 8001
"""
import json
import logging
import os
import re
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from typing import Optional

import torch
import torch.nn.functional as F
from fastapi import FastAPI
from pydantic import BaseModel, Field
from transformers import AutoModel, AutoModelForSeq2SeqLM, AutoTokenizer

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(SCRIPT_DIR, ".env"))
except ImportError:
    pass

DEFAULT_FT_MODEL_DIR = os.path.join(SCRIPT_DIR, "models", "e5-notes-ft")
_env_embed_model = os.getenv("NLP_EMBED_MODEL", "").strip()
if _env_embed_model:
    EMBED_MODEL_NAME = _env_embed_model
elif os.path.isdir(DEFAULT_FT_MODEL_DIR):
    EMBED_MODEL_NAME = DEFAULT_FT_MODEL_DIR
else:
    EMBED_MODEL_NAME = "intfloat/multilingual-e5-base"

SUMMARY_BACKEND = os.getenv("NLP_SUMMARY_BACKEND", "ollama").strip().lower()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "60"))

SUM_MODEL_NAME = os.getenv("NLP_SUM_MODEL", "IlyaGusev/rut5_base_sum_gazeta")
# Порог косинусного сходства для присвоения категории (переопределяется через NLP_CATEGORY_THRESHOLD в .env)
CATEGORY_THRESHOLD = float(os.getenv("NLP_CATEGORY_THRESHOLD", "0.75"))
# Короткие заметки не прогоняем через LLM/ruT5, чтобы модель не додумывала лишние слова
MIN_SUMMARY_CHARS = int(os.getenv("NLP_MIN_SUMMARY_CHARS", "150"))

# Разговорные вводные фразы, которые мешают формированию чистого заголовка
FILLER_PREFIX_RE = re.compile(
    r"^(?:"
    r"ну|так|ээ+|эм+|хм|ладно|окей|ок|слушай|короче|кстати|значит|вот|"
    r"напомни(?:\s+мне)?|не\s+забыть(?:\s+бы)?|не\s+забудь|"
    r"надо(?:\s+бы)?|нужно(?:\s+бы)?|хочу|хотел(?:\s+бы)?|хотелось(?:\s+бы)?|"
    r"пожалуйста|давай|типа|вообще"
    r")[\s,.:;—–-]+",
    re.IGNORECASE,
)


def format_category_passage(category_name: str, use_e5_prefixes: bool) -> str:
    clean_name = category_name.strip()
    if use_e5_prefixes:
        return f"passage: Категория заметок: {clean_name}"
    return clean_name


class AnalyzeRequest(BaseModel):
    text: str = Field(..., min_length=1)
    categories: list[str] = Field(default_factory=list)


class CategoryCandidate(BaseModel):
    name: str
    score: float


class AnalyzeResponse(BaseModel):
    topic: str
    summary: str
    category: Optional[str] = None
    category_score: Optional[float] = None
    top_categories: list[CategoryCandidate] = Field(default_factory=list)


def _is_e5_model(model_name: str) -> bool:
    return "e5" in model_name.lower()


def _parse_ollama_output(raw: str) -> tuple[Optional[str], Optional[str]]:
    topic: Optional[str] = None
    summary: Optional[str] = None
    for line in raw.splitlines():
        clean_line = line.strip().strip("*").strip()
        if not clean_line:
            continue
        upper = clean_line.upper()
        if upper.startswith("ТЕМА:") or upper.startswith("НАЗВАНИЕ:"):
            value = clean_line.split(":", 1)[1].strip().strip('"«»')
            if value:
                topic = value
        elif upper.startswith("СОДЕРЖАНИЕ:") or upper.startswith("САММЕРИ:") or upper.startswith("КРАТКО:"):
            value = clean_line.split(":", 1)[1].strip().strip('"«»')
            if value:
                summary = value
        elif summary is not None:
            summary = f"{summary} {clean_line}".strip()
    return topic, summary


def _post_ollama_chat(system_content: str, user_content: str, num_predict: int, temperature: float = 0.1) -> str:
    payload = json.dumps(
        {
            "model": OLLAMA_MODEL,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": num_predict, "top_p": 0.9},
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_content},
            ],
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        f"{OLLAMA_BASE_URL}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    return ((data.get("message") or {}).get("content") or "").strip()


def _call_ollama_topic_only(text: str) -> str:
    prompt = (
        "Придумай короткое и понятное название для голосовой заметки (2–5 слов, без точки, кавычек и markdown).\n"
        "Используй существительные или краткую формулировку сути, без вводных слов («надо», «нужно», «напомни», «мне»).\n\n"
        "Примеры:\n"
        "Заметка: Ну напомни мне завтра купить молоко, яйца и хлеб\n"
        "Название: Покупка продуктов\n"
        "Заметка: Надо записаться к стоматологу на следующей неделе\n"
        "Название: Запись к стоматологу\n"
        "Заметка: Уточнить у Димы сроки по релизу и отправить план\n"
        "Название: Сроки релиза и план\n\n"
        f"Заметка: {text}\n"
        "Название:"
    )
    raw = _post_ollama_chat(
        system_content="Ты придумываешь короткие заголовки для заметок на русском языке. Верни только одно название без пояснений.",
        user_content=prompt,
        num_predict=40,
        temperature=0.1,
    )
    first_line = next((line.strip() for line in raw.splitlines() if line.strip()), "")
    if not first_line:
        raise ValueError("Ollama вернула пустое название")
    return first_line


def _call_ollama_topic_and_summary(text: str) -> tuple[str, str]:
    prompt = (
        "Прочитай голосовую заметку на русском языке и верни РОВНО ДВЕ строки:\n"
        "ТЕМА: короткое название (2–5 слов, именная фраза или суть дела, без точки, кавычек, markdown и слов-паразитов вроде «надо», «нужно», «мне», «напомни»)\n"
        "СОДЕРЖАНИЕ: краткая суть заметки в 1–2 предложениях без вводных слов\n\n"
        "Примеры:\n"
        "Заметка: Слушай, надо на созвоне обсудить перенос релиза на пятницу и уточнить у Димы статус авторизации.\n"
        "ТЕМА: Обсуждение переноса релиза\n"
        "СОДЕРЖАНИЕ: На созвоне обсудить перенос релиза на пятницу и уточнить у Димы статус авторизации.\n"
        "Заметка: Кстати, в конце месяца проверить списания по карте, оплатить интернет и отложить пятнадцать тысяч.\n"
        "ТЕМА: Контроль расходов за месяц\n"
        "СОДЕРЖАНИЕ: Проверить списания по карте, оплатить интернет и отложить 15 тысяч в конце месяца.\n\n"
        "Не добавляй ничего лишнего, не используй JSON и отвечай строго на русском.\n\n"
        f"Заметка:\n{text}"
    )
    raw = _post_ollama_chat(
        system_content="Ты — русскоязычный ассистент для заметок. Отвечай только на русском языке в формате двух строк: ТЕМА и СОДЕРЖАНИЕ.",
        user_content=prompt,
        num_predict=220,
        temperature=0.1,
    )
    topic, summary = _parse_ollama_output(raw)
    if not topic or not summary:
        raise ValueError(f"Не удалось разобрать ответ Ollama: {raw[:200]}")
    return topic, summary


class NLPModels:
    def __init__(self) -> None:
        requested_device = os.getenv("NLP_DEVICE", "auto").strip().lower()
        if requested_device == "cpu":
            self.device = torch.device("cpu")
        elif requested_device in ("cuda", "gpu"):
            if torch.cuda.is_available():
                self.device = torch.device("cuda")
            else:
                logger.warning("CUDA недоступна для NLP-сервиса — использую CPU")
                self.device = torch.device("cpu")
        elif requested_device == "mps" and torch.backends.mps.is_available():
            self.device = torch.device("mps")
        elif torch.cuda.is_available():
            self.device = torch.device("cuda")
        elif torch.backends.mps.is_available():
            self.device = torch.device("mps")
        else:
            self.device = torch.device("cpu")

        self.use_e5_prefixes = _is_e5_model(EMBED_MODEL_NAME)
        logger.info(
            "Загрузка E5-модели на %s (embed=%s, summary_backend=%s, ollama=%s)...",
            self.device, EMBED_MODEL_NAME, SUMMARY_BACKEND, OLLAMA_MODEL,
        )

        self.embed_tokenizer = AutoTokenizer.from_pretrained(EMBED_MODEL_NAME)
        self.embed_model = AutoModel.from_pretrained(EMBED_MODEL_NAME).to(self.device)
        self.embed_model.eval()

        # ruT5 загружается сразу только при NLP_SUMMARY_BACKEND=rut5;
        # в режиме ollama — лениво, только если Ollama окажется недоступна.
        self.sum_tokenizer: Optional[AutoTokenizer] = None
        self.sum_model: Optional[AutoModelForSeq2SeqLM] = None
        if SUMMARY_BACKEND != "ollama":
            self._ensure_rut5_loaded()

        logger.info("NLP-сервис готов")

    def _ensure_rut5_loaded(self) -> None:
        if self.sum_model is not None and self.sum_tokenizer is not None:
            return
        logger.info("Загрузка резервной модели суммаризации %s на %s...", SUM_MODEL_NAME, self.device)
        self.sum_tokenizer = AutoTokenizer.from_pretrained(SUM_MODEL_NAME)
        self.sum_model = AutoModelForSeq2SeqLM.from_pretrained(SUM_MODEL_NAME).to(self.device)
        self.sum_model.eval()

    @torch.inference_mode()
    def encode(self, texts: list[str]) -> torch.Tensor:
        encoded = self.embed_tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=512,
            return_tensors="pt",
        ).to(self.device)
        output = self.embed_model(**encoded)

        token_embeddings = output.last_hidden_state
        mask = encoded["attention_mask"].unsqueeze(-1).expand(token_embeddings.size()).float()
        summed = torch.sum(token_embeddings * mask, dim=1)
        counts = torch.clamp(mask.sum(dim=1), min=1e-9)
        embeddings = summed / counts
        return F.normalize(embeddings, p=2, dim=1)

    def pick_category(
        self, text: str, categories: list[str]
    ) -> tuple[Optional[str], Optional[float], list[CategoryCandidate]]:
        clean_cats = [c.strip() for c in categories if c and c.strip()]
        if not clean_cats:
            return None, None, []

        query_text = f"query: {text}" if self.use_e5_prefixes else text
        cat_texts = [format_category_passage(c, self.use_e5_prefixes) for c in clean_cats]

        vecs = self.encode([query_text, *cat_texts])
        text_vec = vecs[0:1]
        cat_vecs = vecs[1:]
        scores = torch.matmul(cat_vecs, text_vec.T).squeeze(-1)

        ranked = sorted(
            (
                CategoryCandidate(name=cat, score=round(float(scores[i].item()), 4))
                for i, cat in enumerate(clean_cats)
            ),
            key=lambda item: item.score,
            reverse=True,
        )

        best = ranked[0]
        if best.score < CATEGORY_THRESHOLD:
            return None, best.score, ranked[:3]
        return best.name, best.score, ranked[:3]

    @staticmethod
    def strip_fillers(text: str) -> str:
        cleaned = re.sub(r"\s+", " ", text).strip()
        for _ in range(4):
            updated = FILLER_PREFIX_RE.sub("", cleaned).strip()
            if updated == cleaned:
                break
            cleaned = updated
        if not cleaned:
            return re.sub(r"\s+", " ", text).strip()
        return cleaned[0].upper() + cleaned[1:]

    @torch.inference_mode()
    def _summarize_with_rut5(self, clean: str, max_new_tokens: int = 96, min_length: int = 12) -> str:
        self._ensure_rut5_loaded()
        assert self.sum_tokenizer is not None and self.sum_model is not None
        encoded = self.sum_tokenizer(
            [clean],
            max_length=600,
            padding=True,
            truncation=True,
            return_tensors="pt",
        ).to(self.device)

        output_ids = self.sum_model.generate(
            input_ids=encoded["input_ids"],
            attention_mask=encoded["attention_mask"],
            no_repeat_ngram_size=3,
            num_beams=4,
            min_length=min_length,
            max_new_tokens=max_new_tokens,
        )[0]
        return self.sum_tokenizer.decode(output_ids, skip_special_tokens=True).strip()

    @classmethod
    def clean_topic(cls, raw_topic: str) -> str:
        topic = raw_topic.strip()
        topic = re.sub(r"^(?:тема|название|заголовок)\s*:\s*", "", topic, flags=re.IGNORECASE)
        topic = topic.replace("**", "").replace("*", "").replace("`", "")
        topic = re.sub(r"\s+", " ", topic).strip(" \"'«»„“—–-.,;:!?")
        topic = cls.strip_fillers(topic).strip(" \"'«»„“—–-.,;:!?")
        words = topic.split()
        if len(words) > 6:
            topic = " ".join(words[:6]).rstrip(",;:-—–.")
        if not topic:
            return ""
        return topic[0].upper() + topic[1:]

    def build_topic_and_summary(self, text: str) -> tuple[str, str]:
        clean = re.sub(r"\s+", " ", text).strip()
        if len(clean) < MIN_SUMMARY_CHARS:
            cleaned_text = self.strip_fillers(clean)
            if SUMMARY_BACKEND == "ollama":
                try:
                    topic = self.clean_topic(_call_ollama_topic_only(clean))
                    if topic:
                        return topic, cleaned_text
                except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as e:
                    logger.warning("Ollama недоступна для заголовка (%s), использую fallback", e)
            return self.build_topic(cleaned_text, clean), cleaned_text

        if SUMMARY_BACKEND == "ollama":
            try:
                topic, summary = _call_ollama_topic_and_summary(clean)
                topic = self.clean_topic(topic) or self.build_topic(summary, clean)
                return topic, summary
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as e:
                logger.warning("Ollama недоступна (%s), откат на ruT5", e)

        summary = self._summarize_with_rut5(clean)
        topic = self.build_topic(summary, clean)
        return topic, summary

    @classmethod
    def build_topic(cls, summary: str, text: str) -> str:
        source = summary or text
        normalized = re.sub(r"\s+", " ", source).strip()
        first = re.split(r"[.!?]+", normalized)[0].strip()

        cleaned = cls.strip_fillers(first)
        candidate = cleaned if len(cleaned.split()) >= 2 else first
        words = candidate.split()
        if not words:
            return "Голосовая заметка"

        if len(words) <= 6:
            topic = " ".join(words)
        else:
            topic = " ".join(words[:6]).rstrip(",;:-—–") + "..."

        return topic[0].upper() + topic[1:]


models: Optional[NLPModels] = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global models
    models = NLPModels()
    yield
    models = None


app = FastAPI(title="Notes AI NLP Service", lifespan=lifespan)


@app.get("/health")
def health():
    return {
        "status": "ok" if models is not None else "loading",
        "embed_model": EMBED_MODEL_NAME,
        "summary_backend": SUMMARY_BACKEND,
        "ollama_model": OLLAMA_MODEL,
        "ollama_base_url": OLLAMA_BASE_URL,
        "sum_model": SUM_MODEL_NAME,
        "category_threshold": CATEGORY_THRESHOLD,
        "min_summary_chars": MIN_SUMMARY_CHARS,
    }


@app.post("/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest):
    assert models is not None, "Модели ещё не загружены"
    text = req.text.strip()
    topic, summary = models.build_topic_and_summary(text)
    category, score, top_categories = models.pick_category(text, req.categories)

    logger.info(
        "Категория: %s (score=%s), len=%d, backend=%s, top3=%s",
        category,
        score,
        len(text),
        SUMMARY_BACKEND,
        [(c.name, c.score) for c in top_categories],
    )

    return AnalyzeResponse(
        topic=topic,
        summary=summary,
        category=category,
        category_score=score,
        top_categories=top_categories,
    )
