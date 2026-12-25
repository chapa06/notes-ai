import { Router, Response } from "express";
import express from "express";
import fs from "fs";
import os from "os";
import path from "path";
import crypto from "crypto";
import mongoose from "mongoose";
import { authenticateToken } from "../middleware/auth";
import { OBJECT_ID_REGEX } from "../config";
import { AuthenticatedRequest } from "../types";
import { Category } from "../models/Category";
import { Note } from "../models/Note";
import { encryptNoteFields, serializeNote } from "../lib/crypto";
import { analyzeTranscription, transcribeAudioFile } from "../lib/voiceProcessor";

const router = Router();

const MIME_TO_EXT: Record<string, string> = {
  "audio/webm": ".webm",
  "audio/ogg": ".ogg",
  "audio/mp4": ".m4a",
  "audio/x-m4a": ".m4a",
  "audio/mpeg": ".mp3",
  "audio/wav": ".wav",
  "audio/x-wav": ".wav",
};

function getExtension(contentType: string): string {
  const base = contentType.split(";")[0].trim().toLowerCase();
  return MIME_TO_EXT[base] || ".webm";
}

// POST /api/notes/voice — принимает сырой аудио-поток из браузера,
// транскрибирует через Whisper, анализирует через Ollama, шифрует и сохраняет как заметку.
router.post(
  "/api/notes/voice",
  authenticateToken,
  express.raw({
    type: ["audio/*", "application/octet-stream"],
    limit: "25mb",
  }),
  async (req: AuthenticatedRequest, res: Response) => {
    const body = req.body as Buffer | undefined;
    if (!Buffer.isBuffer(body) || body.length === 0) {
      res.status(400).json({ error: "Аудиофайл пуст или не передан" });
      return;
    }

    const userId = new mongoose.Types.ObjectId(req.user!.id);
    const requestedCatId = req.query.categoryId ? String(req.query.categoryId) : null;

    if (requestedCatId && !OBJECT_ID_REGEX.test(requestedCatId)) {
      res.status(400).json({ error: "Invalid category ID" });
      return;
    }

    const ext = getExtension(req.headers["content-type"] || "audio/webm");
    const tempFile = path.join(os.tmpdir(), `notes-ai-${crypto.randomUUID()}${ext}`);

    try {
      await fs.promises.writeFile(tempFile, body);

      // 1. Транскрибация речи
      const transcription = await transcribeAudioFile(tempFile);

      // 2. Получение доступных категорий пользователя
      const categories = await Category.find({
        $or: [{ userId }, { userId: null }],
        name: { $ne: "Без категории" },
      }).sort({ name: 1 });

      // 3. AI-анализ (тема, summary, категория)
      const analysis = await analyzeTranscription(
        transcription,
        categories.map((c) => c.name)
      );

      // 4. Определение категории: приоритет у явно выбранной пользователем
      let categoryId: mongoose.Types.ObjectId | null = null;
      if (requestedCatId) {
        const exists = categories.find((c) => c._id.toString() === requestedCatId);
        categoryId = exists ? (exists._id as mongoose.Types.ObjectId) : null;
      } else if (analysis.categoryName) {
        const matched = categories.find((c) => c.name === analysis.categoryName);
        categoryId = matched ? (matched._id as mongoose.Types.ObjectId) : null;
      }

      // 5. Шифрование и сохранение
      const encrypted = encryptNoteFields({
        content: transcription,
        topic: analysis.topic,
        summary: analysis.summary,
      });

      const created = await Note.create({
        content: encrypted.content,
        topic: encrypted.topic,
        summary: encrypted.summary,
        source: "web_voice",
        userId,
        categoryId,
        categoryScore: analysis.categoryScore,
        topCategories: analysis.topCategories,
      });

      const populated = await created.populate("categoryId", "name");
      res.status(201).json(serializeNote(populated));
    } catch (err) {
      console.error("❌ Voice note error:", err);
      const isProd = process.env.NODE_ENV === "production";
      res.status(500).json({
        error: isProd
          ? "Не удалось обработать голосовую заметку"
          : (err as Error).message || "Не удалось обработать голосовую заметку",
      });
    } finally {
      if (fs.existsSync(tempFile)) {
        try {
          await fs.promises.unlink(tempFile);
        } catch {
          // ignore cleanup error
        }
      }
    }
  }
);

export default router;
