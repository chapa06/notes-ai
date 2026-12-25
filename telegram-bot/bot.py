"""
Telegram Bot for transcribing voice messages and sending them to the web platform.
Uses local Whisper model with VAD filtering and NLP service / Ollama for AI analysis.
"""
import asyncio
import logging
import os
from typing import Optional

import aiohttp
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from analyzer import NoteAnalyzer
from config import config
from sender import NoteSender
from transcriber import AudioProcessor, WhisperModel

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TELEGRAM_MAX_MESSAGE_LENGTH = 4096


def _truncate_message(text: str, limit: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


class TranscriptionBot:
    """Main bot orchestrator: handles messages, transcription, analysis, and sending."""

    def __init__(self) -> None:
        if not config.TELEGRAM_BOT_TOKEN:
            raise ValueError("TELEGRAM_BOT_TOKEN не найден в переменных окружения")

        self.audio_processor = AudioProcessor()
        self.analyzer = NoteAnalyzer()
        self.sender = NoteSender()
        self._http_session: Optional[aiohttp.ClientSession] = None

        self.application = (
            Application.builder()
            .token(config.TELEGRAM_BOT_TOKEN)
            .connect_timeout(30)
            .read_timeout(30)
            .write_timeout(30)
            .pool_timeout(30)
            .post_init(self._post_init)
            .post_shutdown(self._post_shutdown)
            .build()
        )

        self.application.add_handler(CommandHandler("start", self.handle_start))
        self.application.add_handler(
            MessageHandler(filters.VOICE, self.handle_voice_message)
        )
        self.application.add_handler(
            MessageHandler(filters.AUDIO, self.handle_audio_file)
        )

        logger.info("Бот инициализирован")

    # --- Lifecycle hooks ---------------------------------------------------

    async def _post_init(self, application: Application) -> None:
        """Create shared HTTP session and notify admin once polling initializes."""
        self._http_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=10)
        )
        if config.ADMIN_USER_ID:
            try:
                await application.bot.send_message(
                    chat_id=config.ADMIN_USER_ID,
                    text="Бот для транскрибации запущен!",
                )
            except Exception as e:
                logger.warning(f"Не удалось уведомить админа: {e}")

    async def _post_shutdown(self, _application: Application) -> None:
        """Close shared HTTP sessions cleanly."""
        if self._http_session and not self._http_session.closed:
            await self._http_session.close()
            self._http_session = None
        await self.analyzer.close()

    # --- Categories Fetching -----------------------------------------------

    async def _fetch_categories(self, telegram_id: int) -> list[dict]:
        """Fetch user categories from the web API (always fresh, no cache)."""
        url = f"{config.API_URL.rstrip('/')}/public/categories"
        try:
            session = self._http_session
            owns_session = False
            if session is None or session.closed:
                session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
                owns_session = True
            try:
                async with session.get(
                    url,
                    params={"telegramId": telegram_id},
                    headers={"ngrok-skip-browser-warning": "1"},
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status == 200:
                        categories = await resp.json()
                        logger.info(
                            f"Загружено {len(categories)} категорий с сайта для {telegram_id}"
                        )
                        return categories
                    logger.warning(f"Ошибка получения категорий: HTTP {resp.status}")
            finally:
                if owns_session:
                    await session.close()
        except Exception as e:
            logger.error(f"Ошибка запроса категорий: {e}")
        return []

    # --- Message Handlers --------------------------------------------------

    async def handle_start(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Reply with brief usage instructions."""
        if not update.message:
            return
        await update.message.reply_text(
            "Привет! Отправь мне голосовое сообщение или аудиофайл — "
            "я распознаю речь, выделю тему, краткое содержание, подберу категорию "
            "и сохраню заметку на платформе."
        )

    async def _download_file(
        self, file, user_id: int, message_id: int, prefix: str, ext: str
    ) -> str:
        """Download a Telegram file and return the local path."""
        os.makedirs(config.DOWNLOADS_DIR, exist_ok=True)
        file_path = os.path.join(
            config.DOWNLOADS_DIR, f"{prefix}_{user_id}_{message_id}.{ext}"
        )
        await file.download_to_drive(file_path)
        return file_path

    async def _process_and_reply(
        self,
        update: Update,
        file_path: str,
        user_id: int,
        username: str,
        message_id: int,
        original_filename: Optional[str] = None,
    ) -> None:
        """Common processing pipeline: transcribe -> analyze -> send -> reply."""
        message = update.message
        if not message:
            return

        status_msg = await message.reply_text("Распознаю речь...")

        try:
            # 1. Transcribe while status says "Распознаю речь..."
            transcription = await asyncio.to_thread(
                self.audio_processor.transcribe, file_path
            )

            # 2. Fetch fresh categories and analyze
            await status_msg.edit_text("Анализирую и категоризирую...")
            categories = await self._fetch_categories(user_id)
            note_analysis = await self.analyzer.analyze(transcription, categories)

            # 3. Send to website before showing final confirmation
            sent_ok = await asyncio.to_thread(
                self.sender.send,
                user_id=user_id,
                username=username,
                transcription=transcription,
                message_id=message_id,
                note_analysis=note_analysis,
                original_filename=original_filename,
            )

            # 4. Reply with truncated text respecting Telegram's 4096 char limit
            status_line = (
                "Сохранено на сайте."
                if sent_ok
                else "Не удалось отправить на сайт — заметка сохранена локально."
            )
            score = note_analysis.get("category_score")
            cat_label = note_analysis.get("category") or "Без категории"
            if score is not None:
                cat_label = f"{cat_label} ({round(score * 100)}%)"

            reply_text = (
                f"Тема: {note_analysis.get('topic') or 'Без темы'}\n"
                f"Категория: {cat_label}\n"
                f"Статус: {status_line}\n\n"
                f"Краткое содержание:\n{note_analysis.get('summary') or ''}"
            ).strip()
            await status_msg.edit_text(_truncate_message(reply_text))
        except Exception as e:
            logger.error(f"Ошибка обработки: {e}")
            error_text = _truncate_message(f"Ошибка: {str(e)}")
            try:
                await status_msg.edit_text(error_text)
            except Exception:
                await message.reply_text(error_text)
        finally:
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except Exception as e:
                    logger.warning(f"Не удалось удалить временный файл {file_path}: {e}")

    async def handle_voice_message(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle incoming voice messages."""
        if not update.message or not update.message.voice or not update.effective_user:
            return

        user_id = update.effective_user.id
        username = update.effective_user.username or update.effective_user.first_name
        logger.info(f"Голосовое от {username} (ID: {user_id})")

        try:
            voice_file = await update.message.voice.get_file()
            file_path = await self._download_file(
                voice_file, user_id, update.message.message_id, "voice", "ogg"
            )
        except Exception as e:
            logger.error(f"Ошибка скачивания голосового: {e}")
            await update.message.reply_text(f"Не удалось скачать голосовое: {e}")
            return

        await self._process_and_reply(
            update, file_path, user_id, username, update.message.message_id
        )

    async def handle_audio_file(
        self, update: Update, _context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle incoming audio files."""
        if not update.message or not update.message.audio or not update.effective_user:
            return

        user_id = update.effective_user.id
        username = update.effective_user.username or update.effective_user.first_name
        logger.info(f"Аудиофайл от {username} (ID: {user_id})")

        try:
            audio_file = await update.message.audio.get_file()
            ext = AudioProcessor.get_file_extension(audio_file.file_path or "")
            file_path = await self._download_file(
                audio_file, user_id, update.message.message_id, "audio", ext
            )
        except Exception as e:
            logger.error(f"Ошибка скачивания аудиофайла: {e}")
            await update.message.reply_text(f"Не удалось скачать аудиофайл: {e}")
            return

        await self._process_and_reply(
            update,
            file_path,
            user_id,
            username,
            update.message.message_id,
            original_filename=update.message.audio.file_name,
        )


def main() -> None:
    """Entry point."""
    try:
        bot = TranscriptionBot()
        # Preload Whisper synchronously before starting polling loop
        WhisperModel.get_instance()
        bot.application.run_polling(allowed_updates=Update.ALL_TYPES)
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем")
    except Exception as e:
        logger.error(f"Критическая ошибка: {e}")
        raise


if __name__ == "__main__":
    main()
