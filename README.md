# Notes AI

Система голосовых заметок с веб-интерфейсом, Telegram-ботом, локальным гибридным NLP-сервисом и шифрованием заметок в MongoDB (AES-256-GCM).

## Автор

**Чаплюк Егор Александрович**

- Группа: КБ-231
- Направление: Кибербезопасность
- Вид проекта: курсовая работа

## Архитектура

- **Транскрибация:** локальный Whisper (VAD + FFmpeg), устройство настраивается через `WHISPER_DEVICE` (`cpu` / `cuda` / `mps`).
- **Категоризация:** дообученная `intfloat/multilingual-e5-base` (InfoNCE, mean pooling + L2-нормализация, косинусное сходство). Возвращает лучшую категорию, `category_score` и `top_categories` (топ-3).
- **Название и краткое содержание:** локальная **Ollama** (`qwen2.5:3b`). Для коротких заметок (`< 150` символов) LLM генерирует только название, а текст остаётся без изменений; для длинных — `ТЕМА` и `СОДЕРЖАНИЕ`. При недоступности Ollama сервис автоматически откатывается на `IlyaGusev/rut5_base_sum_gazeta`.
- **Безопасность:** поля `content`, `topic`, `summary` шифруются алгоритмом **AES-256-GCM** (уникальный 12-байтный IV + `authTag`) через `server/lib/crypto.ts`. Ключами управляет `server/lib/secrets.ts` (`env` / `*_FILE`, валидация при старте). Метаданные остаются открытыми для индексов MongoDB.

## Основные модули

- **`server/lib/crypto.ts`** — `encryptText`, `decryptText`, `encryptNoteFields`, `serializeNote`.
- **`server/lib/secrets.ts`** — `SecretsManager` (`validateOnStartup`, `getEncryptionKey`, маскирование в логах).
- **`server/lib/voiceProcessor.ts`** — вызов `transcribe_cli.py` и анализ через NLP-сервис / Ollama.
- **`server/routes/voice.ts`** — `POST /api/notes/voice` (запись из веб-интерфейса).
- **`telegram-bot/nlp_service.py`** — FastAPI-сервис (`/health`, `/analyze`).
- **`telegram-bot/generate_train_data.py`**, **`finetune_e5.py`**, **`calc.py`**, **`eval_notes.json`** — датасет, дообучение и оценка метрик E5.
- **`scripts/`** — `generate-secrets.ts`, `encrypt-existing-notes.ts`, `test-ingestion.ts`.

Веса дообученных моделей (`telegram-bot/models/`), `.venv/`, `.env` и временные аудиофайлы исключены через `.gitignore`.

## Метрики дообучения E5 (`eval_notes.json`, 60 заметок)

| Модель | Данные обучения | Accuracy | Macro-F1 | Top-3 | Разрыв pos / neg |
|---|---|---:|---:|---:|---:|
| `intfloat/multilingual-e5-base` (базовая) | — | 0.7000 | 0.7044 | 0.9500 | 0.012 |
| `models/e5-notes-ft` (v1) | 1 000 заметок, 12 категорий | **0.9500** | **0.9510** | **1.0000** | 0.506 |
| `models/e5-notes-ft-v2` (v2) | 2 400 заметок, 20 категорий | 0.9333 | 0.9345 | **1.0000** | **0.517** |

Рекомендуемый `NLP_CATEGORY_THRESHOLD`: `0.22` (v1) / `0.20` (v2).

## Производительность шифрования (AES-256-GCM)

- 1 КБ: `1024 → 1417 Б` (`+38,4%`), шифрование `17,34 мкс`, расшифровка `15,1 мкс`.
- 100 КБ: `102400 → 136585 Б` (`+33,4%`), шифрование `457,98 мкс`, расшифровка `993,63 мкс`.
- Пакетная расшифровка и поиск по 1 000 заметкам: в среднем `15,91 мс` (`p95 = 20,34 мс`).

## Быстрый старт

1. Скопируйте `.env.example → .env` и `telegram-bot/.env.example → telegram-bot/.env`, сгенерируйте секреты:
   ```bash
   npx tsx scripts/generate-secrets.ts
   ```
2. Поднимите MongoDB:
   ```bash
   docker compose up -d
   ```
3. Скачайте модель Ollama:
   ```bash
   ollama pull qwen2.5:3b
   ```
4. Запустите NLP-сервис:
   ```bash
   cd telegram-bot
   python -m venv ../.venv
   ..\.venv\Scripts\activate
   pip install -r requirements.txt -r requirements-nlp.txt
   uvicorn nlp_service:app --host 127.0.0.1 --port 8001
   ```
5. Запустите сервер и фронтенд:
   ```bash
   npm install
   npm run dev        # или: npm run build && npm start
   ```
6. Запустите Telegram-бота:
   ```bash
   cd telegram-bot
   python bot.py
   ```