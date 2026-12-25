import crypto from "crypto";
import { secrets } from "./secrets";

const ALGORITHM = "aes-256-gcm";
const IV_LENGTH = 12; // Рекомендованная длина IV для GCM (96 бит)
const ENCRYPTED_PREFIX = "enc:v1:";

export interface NoteTextFields {
  content?: string | null;
  topic?: string | null;
  summary?: string | null;
}

export function isEncrypted(value: string | null | undefined): boolean {
  return typeof value === "string" && value.startsWith(ENCRYPTED_PREFIX);
}

/**
 * Шифрует строку с помощью AES-256-GCM.
 * Формат: enc:v1:<iv_base64>:<authTag_base64>:<ciphertext_base64>
 * Повторное шифрование уже зашифрованной строки не выполняется.
 */
export function encryptText(plaintext: string): string {
  if (!plaintext || isEncrypted(plaintext)) {
    return plaintext;
  }

  const key = secrets.getEncryptionKey();
  const iv = crypto.randomBytes(IV_LENGTH);
  const cipher = crypto.createCipheriv(ALGORITHM, key, iv);

  const encrypted = Buffer.concat([cipher.update(plaintext, "utf8"), cipher.final()]);
  const authTag = cipher.getAuthTag();

  return `${ENCRYPTED_PREFIX}${iv.toString("base64")}:${authTag.toString("base64")}:${encrypted.toString("base64")}`;
}

/**
 * Расшифровывает строку формата enc:v1:...
 * Для старых незашифрованных заметок возвращает исходный текст без изменений.
 */
export function decryptText(ciphertext: string): string {
  if (!ciphertext || !isEncrypted(ciphertext)) {
    return ciphertext;
  }

  const payload = ciphertext.slice(ENCRYPTED_PREFIX.length);
  const parts = payload.split(":");
  if (parts.length !== 3) {
    throw new Error("Повреждённый формат зашифрованной заметки");
  }

  const [ivB64, authTagB64, dataB64] = parts;
  const iv = Buffer.from(ivB64, "base64");
  const authTag = Buffer.from(authTagB64, "base64");
  const data = Buffer.from(dataB64, "base64");

  const key = secrets.getEncryptionKey();
  const decipher = crypto.createDecipheriv(ALGORITHM, key, iv);
  decipher.setAuthTag(authTag);

  const decrypted = Buffer.concat([decipher.update(data), decipher.final()]);
  return decrypted.toString("utf8");
}

export function encryptOptionalText(value: string | null | undefined): string | undefined {
  if (value === undefined || value === null) return undefined;
  return encryptText(value);
}

export function decryptOptionalText(value: string | null | undefined): string | undefined {
  if (value === undefined || value === null) return undefined;
  try {
    return decryptText(value);
  } catch (err) {
    console.error("❌ Ошибка расшифровки поля заметки:", (err as Error).message);
    return "[Не удалось расшифровать заметку]";
  }
}

export function encryptNoteFields<T extends NoteTextFields>(fields: T): T {
  const result = { ...fields };
  if (typeof result.content === "string") {
    result.content = encryptText(result.content);
  }
  if (typeof result.topic === "string") {
    result.topic = encryptText(result.topic);
  }
  if (typeof result.summary === "string") {
    result.summary = encryptText(result.summary);
  }
  return result;
}

export function serializeNote(note: {
  _id: unknown;
  content: string;
  topic?: string | null;
  summary?: string | null;
  source?: string | null;
  isArchived: boolean;
  createdAt: Date;
  categoryId?: { _id: unknown; name: string } | null | unknown;
  categoryScore?: number | null;
  topCategories?: { name: string; score: number }[];
}) {
  const cat = note.categoryId as { _id?: unknown; name?: string } | null | undefined;
  return {
    id: note._id,
    content: decryptOptionalText(note.content) ?? "",
    topic: decryptOptionalText(note.topic),
    summary: decryptOptionalText(note.summary),
    source: note.source,
    isArchived: note.isArchived,
    createdAt: note.createdAt,
    category: cat && cat._id ? { id: cat._id, name: cat.name ?? "" } : null,
    categoryScore: typeof note.categoryScore === "number" ? note.categoryScore : null,
    topCategories: Array.isArray(note.topCategories)
      ? note.topCategories.map((c) => ({ name: c.name, score: c.score }))
      : [],
  };
}
