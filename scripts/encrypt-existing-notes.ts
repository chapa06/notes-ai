import mongoose from "mongoose";
import { MONGODB_URI } from "../server/config";
import { secrets } from "../server/lib/secrets";
import { Note } from "../server/models/Note";
import { encryptText, isEncrypted } from "../server/lib/crypto";

async function main() {
  secrets.validateOnStartup();
  await mongoose.connect(MONGODB_URI);

  const notes = await Note.find({});
  let updated = 0;

  for (const note of notes) {
    let changed = false;

    if (note.content && !isEncrypted(note.content)) {
      note.content = encryptText(note.content);
      changed = true;
    }
    if (note.topic && !isEncrypted(note.topic)) {
      note.topic = encryptText(note.topic);
      changed = true;
    }
    if (note.summary && !isEncrypted(note.summary)) {
      note.summary = encryptText(note.summary);
      changed = true;
    }

    if (changed) {
      note.updatedAt = new Date();
      await note.save();
      updated++;
    }
  }

  console.log(`✅ Готово. Зашифровано заметок: ${updated} из ${notes.length}`);
  await mongoose.disconnect();
}

main().catch((err) => {
  console.error("❌ Ошибка миграции:", err);
  process.exit(1);
});
