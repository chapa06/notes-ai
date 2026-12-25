import { execFile } from "child_process";
import fs from "fs";
import path from "path";

const ANALYZER_BACKEND = (process.env.ANALYZER_BACKEND || "nlp").toLowerCase();
const NLP_SERVICE_URL = (process.env.NLP_SERVICE_URL || "http://localhost:8001").replace(/\/$/, "");
const OLLAMA_BASE_URL = process.env.OLLAMA_BASE_URL || "http://localhost:11434";
const OLLAMA_MODEL = process.env.OLLAMA_MODEL || "qwen2.5:1.5b";

export interface CategoryCandidate {
  name: string;
  score: number;
}

export interface AnalyzedNote {
  topic: string;
  summary: string;
  categoryName: string | null;
  categoryScore: number | null;
  topCategories: CategoryCandidate[];
}

function resolvePythonExecutable(): string {
  const candidates = [
    path.join(process.cwd(), ".venv", "Scripts", "python.exe"),
    path.join(process.cwd(), ".venv", "bin", "python"),
    path.join(process.cwd(), "telegram-bot", ".venv", "Scripts", "python.exe"),
    path.join(process.cwd(), "telegram-bot", ".venv", "bin", "python"),
  ];

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return process.platform === "win32" ? "python" : "python3";
}

/**
 * Транскрибирует аудиофайл через telegram-bot/transcribe_cli.py (Whisper + VAD + FFmpeg).
 */
export function transcribeAudioFile(filePath: string): Promise<string> {
  const pythonBin = resolvePythonExecutable();
  const botDir = path.join(process.cwd(), "telegram-bot");
  const scriptPath = path.join(botDir, "transcribe_cli.py");

  if (!fs.existsSync(scriptPath)) {
    return Promise.reject(new Error("Скрипт transcribe_cli.py не найден в telegram-bot/"));
  }

  return new Promise((resolve, reject) => {
    execFile(
      pythonBin,
      [scriptPath, filePath],
      {
        cwd: botDir,
        timeout: 180_000,
        maxBuffer: 10 * 1024 * 1024,
        env: { ...process.env, PYTHONIOENCODING: "utf-8" },
      },
      (err, stdout, stderr) => {
        if (err) {
          console.error("❌ Whisper CLI error:", stderr || err.message);
          reject(new Error(`Ошибка транскрибации: ${stderr.trim() || err.message}`));
          return;
        }

        try {
          const parsed = JSON.parse(stdout.trim()) as { text?: string };
          const text = (parsed.text || "").trim();
          if (!text) {
            reject(new Error("Не удалось распознать речь в записи"));
            return;
          }
          resolve(text);
        } catch {
          reject(new Error("Некорректный ответ от Whisper CLI"));
        }
      }
    );
  });
}

function fallbackTopic(text: string): string {
  const clean = text.replace(/\s+/g, " ").trim();
  const firstSentence = clean.split(/[.!?]+/).find((s) => s.trim().length > 10) || clean;
  const words = firstSentence.trim().split(/\s+/);
  return words.slice(0, 7).join(" ") + (words.length > 7 ? "..." : "");
}

function fallbackSummary(text: string): string {
  const clean = text.replace(/\s+/g, " ").trim();
  const sentences = clean
    .split(/[.!?]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 20);
  if (sentences.length <= 3) return clean;
  return `${sentences[0]}.\n${sentences[Math.floor(sentences.length / 2)]}.\n${sentences[sentences.length - 1]}.`;
}

function matchCategory(suggested: string | undefined, available: string[]): string | null {
  if (!suggested || available.length === 0) return null;
  const lower = suggested.trim().toLowerCase();
  const exact = available.find((c) => c.toLowerCase() === lower);
  if (exact) return exact;
  return (
    available.find((c) => c.toLowerCase().includes(lower) || lower.includes(c.toLowerCase())) ||
    null
  );
}

/**
 * Анализирует транскрибированный текст через FastAPI NLP-сервис или локальную Ollama.
 * Если сервис недоступен, использует лёгкий fallback без падения запроса.
 */
export async function analyzeTranscription(
  text: string,
  categoryNames: string[]
): Promise<AnalyzedNote> {
  if (ANALYZER_BACKEND === "nlp") {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 45_000);
      const resp = await fetch(`${NLP_SERVICE_URL}/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ text, categories: categoryNames }),
      }).finally(() => clearTimeout(timer));

      if (!resp.ok) {
        throw new Error(`NLP service HTTP ${resp.status}`);
      }

      const data = (await resp.json()) as {
        topic?: string;
        summary?: string;
        category?: string | null;
        category_score?: number | null;
        top_categories?: CategoryCandidate[];
      };

      return {
        topic: data.topic?.trim() || fallbackTopic(text),
        summary: data.summary?.trim() || fallbackSummary(text),
        categoryName: data.category || null,
        categoryScore: typeof data.category_score === "number" ? data.category_score : null,
        topCategories: Array.isArray(data.top_categories) ? data.top_categories : [],
      };
    } catch (err) {
      console.warn("⚠️ NLP-сервис недоступен, используется fallback:", (err as Error).message);
      return {
        topic: fallbackTopic(text),
        summary: fallbackSummary(text),
        categoryName: null,
        categoryScore: null,
        topCategories: [],
      };
    }
  }

  const catList = categoryNames.length > 0 ? categoryNames.map((c) => `- ${c}`).join("\n") : "—";
  const prompt =
    categoryNames.length > 0
      ? `Проанализируй текст заметки на русском языке и выдели САМУЮ ВАЖНУЮ мысль.\n\n` +
        `Доступные категории:\n${catList}\n\n` +
        `Верни ответ строго в JSON:\n` +
        `{"topic":"Короткая тема (3-7 слов)","summary":"Главный смысл одним-двумя предложениями","category":"Название из списка выше"}\n\n` +
        `Текст заметки:\n${text}`
      : `Проанализируй текст заметки на русском языке и выдели САМУЮ ВАЖНУЮ мысль.\n\n` +
        `Верни ответ строго в JSON:\n` +
        `{"topic":"Короткая тема (3-7 слов)","summary":"Главный смысл одним-двумя предложениями"}\n\n` +
        `Текст заметки:\n${text}`;

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 45_000);

    const resp = await fetch(`${OLLAMA_BASE_URL}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({
        model: OLLAMA_MODEL,
        stream: false,
        options: { temperature: 0.3, num_predict: 400, top_p: 0.9 },
        messages: [
          {
            role: "system",
            content: "Ты — русскоязычный ассистент. Отвечай ТОЛЬКО на русском языке строго в формате JSON.",
          },
          { role: "user", content: prompt },
        ],
      }),
    }).finally(() => clearTimeout(timer));

    if (!resp.ok) {
      throw new Error(`Ollama HTTP ${resp.status}`);
    }

    const data = (await resp.json()) as { message?: { content?: string } };
    const raw = (data.message?.content || "").trim();
    const match = raw.match(/\{[\s\S]*\}/);
    const parsed = JSON.parse(match ? match[0] : raw) as {
      topic?: string;
      summary?: string;
      category?: string;
    };

    return {
      topic: parsed.topic?.trim() || fallbackTopic(text),
      summary: parsed.summary?.trim() || fallbackSummary(text),
      categoryName: matchCategory(parsed.category, categoryNames),
      categoryScore: null,
      topCategories: [],
    };
  } catch (err) {
    console.warn("⚠️ Ollama недоступна, используется fallback-анализ:", (err as Error).message);
    return {
      topic: fallbackTopic(text),
      summary: fallbackSummary(text),
      categoryName: null,
      categoryScore: null,
      topCategories: [],
    };
  }
}
