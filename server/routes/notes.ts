import { Router, Response } from "express";
import mongoose from "mongoose";
import { authenticateToken } from "../middleware/auth";
import { OBJECT_ID_REGEX } from "../config";
import { AuthenticatedRequest } from "../types";
import { Note } from "../models/Note";
import { Category } from "../models/Category";
import { encryptNoteFields, serializeNote } from "../lib/crypto";

const router = Router();

// Get Notes
router.get("/api/notes", authenticateToken, async (req: AuthenticatedRequest, res: Response) => {
  const { categoryId, search, archived } = req.query;
  const filter: Record<string, unknown> = { userId: new mongoose.Types.ObjectId(req.user!.id) };

  if (categoryId) {
    const catIdStr = String(categoryId);
    if (catIdStr === "none") {
      filter.categoryId = null;
    } else if (!OBJECT_ID_REGEX.test(catIdStr)) {
      res.status(400).json({ error: "Invalid category ID" });
      return;
    } else {
      filter.categoryId = new mongoose.Types.ObjectId(catIdStr);
    }
  }
  filter.isArchived = archived === "true";

  try {
    const notes = await Note.find(filter)
      .populate("categoryId", "name")
      .sort({ createdAt: -1 });

    const serialized = notes.map((n) => serializeNote(n));
    const searchStr = search ? String(search).trim().toLowerCase() : "";

    const result = searchStr
      ? serialized.filter(
          (n) =>
            n.content.toLowerCase().includes(searchStr) ||
            (n.topic?.toLowerCase().includes(searchStr) ?? false) ||
            (n.summary?.toLowerCase().includes(searchStr) ?? false)
        )
      : serialized;

    res.json(result);
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: "Database error" });
  }
});

// Update Note (Archive/Move/Rename)
router.patch("/api/notes/:id", authenticateToken, async (req: AuthenticatedRequest, res: Response) => {
  const { id } = req.params;
  if (!OBJECT_ID_REGEX.test(id)) {
    res.status(400).json({ error: "Invalid note ID" });
    return;
  }

  const { isArchived, categoryId, topic, summary } = req.body;

  try {
    const userObjectId = new mongoose.Types.ObjectId(req.user!.id);
    const update: Record<string, unknown> = { updatedAt: new Date() };
    if (isArchived !== undefined) update.isArchived = isArchived;
    if (categoryId !== undefined) {
      const existingNote = await Note.findOne({ _id: id, userId: userObjectId }).select("categoryId categoryScore topCategories");
      if (!existingNote) {
        res.status(404).json({ error: "Note not found" });
        return;
      }

      if (categoryId === null || categoryId === "") {
        update.categoryId = null;
        update.categoryScore = null;
      } else if (typeof categoryId === "string" && OBJECT_ID_REGEX.test(categoryId)) {
        const category = await Category.findOne({
          _id: new mongoose.Types.ObjectId(categoryId),
          $or: [{ userId: userObjectId }, { userId: null }],
        });
        if (!category) {
          res.status(404).json({ error: "Category not found" });
          return;
        }
        update.categoryId = category._id;

        const isSameCategory =
          existingNote.categoryId !== null &&
          String(existingNote.categoryId) === String(category._id);
        if (!isSameCategory) {
          const targetName = category.name.trim().toLowerCase();
          const matched = (existingNote.topCategories || []).find(
            (c) => c.name.trim().toLowerCase() === targetName
          );
          update.categoryScore = matched ? matched.score : null;
        }
      } else {
        res.status(400).json({ error: "Invalid category ID" });
        return;
      }
    }

    const encrypted = encryptNoteFields({ topic, summary });
    if (encrypted.topic !== undefined) update.topic = encrypted.topic;
    if (encrypted.summary !== undefined) update.summary = encrypted.summary;

    const note = await Note.findOneAndUpdate(
      { _id: id, userId: userObjectId },
      { $set: update },
      { new: true }
    ).populate("categoryId", "name");

    if (!note) {
      res.status(404).json({ error: "Note not found" });
      return;
    }
    res.json(serializeNote(note));
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: "Database error" });
  }
});

// Delete Note
router.delete("/api/notes/:id", authenticateToken, async (req: AuthenticatedRequest, res: Response) => {
  const { id } = req.params;
  if (!OBJECT_ID_REGEX.test(id)) {
    res.status(400).json({ error: "Invalid note ID" });
    return;
  }

  try {
    await Note.findOneAndDelete({
      _id: id,
      userId: new mongoose.Types.ObjectId(req.user!.id),
    });
    res.sendStatus(204);
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: "Database error" });
  }
});
export default router;
