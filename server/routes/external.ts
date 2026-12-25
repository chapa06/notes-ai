import { Router, Response, NextFunction, Request } from "express";
import crypto from "crypto";
import { API_KEY, NODE_ENV } from "../config";
import { getOrCreateUser } from "../models/helpers";
import { Category } from "../models/Category";
import { Note } from "../models/Note";
import { CreateNoteBody } from "../types";
import { encryptNoteFields, serializeNote } from "../lib/crypto";

const router = Router();

function safeCompare(a: string, b: string): boolean {
  const hashA = crypto.createHash("sha256").update(a).digest();
  const hashB = crypto.createHash("sha256").update(b).digest();
  return crypto.timingSafeEqual(hashA, hashB);
}

function verifyExternalApiKey(req: Request, res: Response, next: NextFunction): void {
  if (!API_KEY) {
    if (NODE_ENV === "production") {
      res.status(503).json({ error: "External API is not configured" });
      return;
    }
    console.warn("⚠️ API_KEY is not set; allowing /api/external/notes in development mode");
    next();
    return;
  }

  const authHeader = req.headers.authorization;
  const token = authHeader?.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";

  if (!token || !safeCompare(token, API_KEY)) {
    res.status(401).json({ error: "Unauthorized" });
    return;
  }

  next();
}

// External API: Receive Note
router.post("/api/external/notes", verifyExternalApiKey, async (req, res: Response) => {
  const {
    telegramId,
    content,
    categoryName,
    externalId,
    source,
    topic,
    summary,
    categoryScore,
    topCategories,
  } = req.body as CreateNoteBody;

  if (!telegramId || !content) {
    res.status(400).json({ error: "Missing required fields" });
    return;
  }

  try {
    const user = await getOrCreateUser(String(telegramId));
    if (!user) {
      res.status(404).json({ error: "User not found" });
      return;
    }

    const trimmedCategory = typeof categoryName === "string" ? categoryName.trim() : "";
    let categoryId = null;

    if (trimmedCategory && trimmedCategory.toLowerCase() !== "без категории") {
      const existing = await Category.findOne({
        name: trimmedCategory,
        $or: [{ userId: user._id }, { userId: null }],
      }).sort({ userId: -1 });

      if (existing) {
        categoryId = existing._id;
      } else {
        const cat = await Category.findOneAndUpdate(
          { userId: user._id, name: trimmedCategory },
          {
            $set: {
              name: trimmedCategory,
              userId: user._id,
            },
          },
          { upsert: true, new: true }
        );
        categoryId = cat._id;
      }
    }

    const encrypted = encryptNoteFields({ content, topic, summary });
    const normalizedScore = typeof categoryScore === "number" ? categoryScore : null;
    const normalizedTop = Array.isArray(topCategories)
      ? topCategories
          .filter(
            (c): c is { name: string; score: number } =>
              Boolean(c) && typeof c.name === "string" && typeof c.score === "number"
          )
          .slice(0, 5)
      : [];

    let note;
    if (externalId) {
      note = await Note.findOneAndUpdate(
        { externalId, userId: user._id },
        {
          $set: {
            content: encrypted.content,
            topic: encrypted.topic,
            summary: encrypted.summary,
            source,
            userId: user._id,
            categoryId,
            categoryScore: normalizedScore,
            topCategories: normalizedTop,
            updatedAt: new Date(),
          },
        },
        { upsert: true, new: true }
      ).populate("categoryId", "name");
    } else {
      const created = await Note.create({
        content: encrypted.content,
        topic: encrypted.topic,
        summary: encrypted.summary,
        source,
        userId: user._id,
        categoryId,
        categoryScore: normalizedScore,
        topCategories: normalizedTop,
      });
      note = await created.populate("categoryId", "name");
    }

    res.status(201).json(serializeNote(note));
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: "Internal server error" });
  }
});

export default router;
