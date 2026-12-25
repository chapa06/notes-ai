import fs from "fs";
import crypto from "crypto";
import dotenv from "dotenv";

dotenv.config();

export type SecretName =
  | "MONGODB_URI"
  | "JWT_SECRET"
  | "NOTES_ENCRYPTION_KEY"
  | "API_KEY"
  | "TELEGRAM_BOT_TOKEN";

interface SecretSpec {
  requiredInProd: boolean;
  minLength?: number;
  devFallback?: () => string;
  description: string;
}

const SECRET_SPECS: Record<SecretName, SecretSpec> = {
  MONGODB_URI: {
    requiredInProd: true,
    devFallback: () => "mongodb://localhost:27017/notes_hub",
    description: "Строка подключения к MongoDB",
  },
  JWT_SECRET: {
    requiredInProd: true,
    minLength: 32,
    devFallback: () => "dev-only-jwt-secret-change-in-production-32b",
    description: "Секрет подписи JWT-токенов (минимум 32 символа)",
  },
  NOTES_ENCRYPTION_KEY: {
    requiredInProd: true,
    minLength: 32,
    description: "Ключ шифрования заметок AES-256-GCM (32 байта в hex/base64)",
  },
  API_KEY: {
    requiredInProd: true,
    minLength: 16,
    devFallback: () => "",
    description: "API-ключ для /api/external/notes (передаётся ботом)",
  },
  TELEGRAM_BOT_TOKEN: {
    requiredInProd: true,
    devFallback: () => "",
    description: "Токен Telegram-бота для проверки подписи виджета входа",
  },
};

const KNOWN_WEAK_DEFAULTS = new Set([
  "notes-hub-secret-key",
  "your_strong_password",
  "changeme",
  "secret",
]);

class SecretsManager {
  private readonly cache = new Map<SecretName, string>();
  private readonly nodeEnv: string;

  constructor() {
    this.nodeEnv = process.env.NODE_ENV || "development";
  }

  public isProduction(): boolean {
    return this.nodeEnv === "production";
  }

  /**
   * Загружает секрет из <NAME>_FILE (Docker Secrets / k8s / Vault Agent)
   * или из переменной окружения <NAME>.
   */
  public get(name: SecretName): string {
    const cached = this.cache.get(name);
    if (cached !== undefined) {
      return cached;
    }

    const filePath = process.env[`${name}_FILE`];
    let value = "";

    if (filePath) {
      try {
        value = fs.readFileSync(filePath, "utf8").trim();
      } catch (err) {
        throw new Error(
          `Не удалось прочитать секрет ${name} из файла ${filePath}: ${(err as Error).message}`
        );
      }
    } else {
      value = (process.env[name] || "").trim();
    }

    if (!value) {
      const spec = SECRET_SPECS[name];
      if (!this.isProduction() && spec.devFallback) {
        value = spec.devFallback();
      }
    }

    this.cache.set(name, value);
    return value;
  }

  /**
   * Возвращает 32-байтовый ключ для AES-256-GCM.
   * Поддерживает 64-символьный hex, base64 (32 байта) или произвольную фразу (SHA-256).
   */
  public getEncryptionKey(): Buffer {
    const raw = this.get("NOTES_ENCRYPTION_KEY");

    if (!raw) {
      if (this.isProduction()) {
        throw new Error(
          "NOTES_ENCRYPTION_KEY не задан. Сгенерируйте ключ командой: npx tsx scripts/generate-secrets.ts"
        );
      }
      // В development выводим детерминированный ключ из JWT_SECRET, чтобы заметки
      // оставались читаемыми после перезапуска сервера.
      const jwtSecret = this.get("JWT_SECRET");
      return crypto.createHash("sha256").update(`dev-enc:${jwtSecret}`).digest();
    }

    if (/^[0-9a-fA-F]{64}$/.test(raw)) {
      return Buffer.from(raw, "hex");
    }

    const base64Buf = Buffer.from(raw, "base64");
    if (base64Buf.length === 32 && base64Buf.toString("base64") === raw) {
      return base64Buf;
    }

    return crypto.createHash("sha256").update(raw, "utf8").digest();
  }

  public has(name: SecretName): boolean {
    return this.get(name).length > 0;
  }

  public static mask(value: string): string {
    if (!value) return "<не задано>";
    if (value.length <= 8) return "***";
    return `${value.slice(0, 4)}…${value.slice(-4)}`;
  }

  /**
   * Проверяет все секреты при старте приложения.
   * В production завершает запуск с ошибкой при отсутствии или слабости секретов.
   */
  public validateOnStartup(): void {
    const errors: string[] = [];
    const warnings: string[] = [];

    for (const [name, spec] of Object.entries(SECRET_SPECS) as [SecretName, SecretSpec][]) {
      const value = this.get(name);

      if (!value) {
        if (this.isProduction() && spec.requiredInProd) {
          errors.push(`Отсутствует обязательный секрет ${name} (${spec.description})`);
        } else if (spec.requiredInProd) {
          warnings.push(`Секрет ${name} не задан (${spec.description}) — используется dev-режим`);
        }
        continue;
      }

      if (KNOWN_WEAK_DEFAULTS.has(value)) {
        const msg = `Секрет ${name} использует небезопасное значение по умолчанию`;
        if (this.isProduction()) errors.push(msg);
        else warnings.push(msg);
      }

      if (spec.minLength && value.length < spec.minLength) {
        const msg = `Секрет ${name} слишком короткий (длина ${value.length}, минимум ${spec.minLength})`;
        if (this.isProduction()) errors.push(msg);
        else warnings.push(msg);
      }
    }

    for (const w of warnings) {
      console.warn(`⚠️ [Secrets] ${w}`);
    }

    if (errors.length > 0) {
      console.error("❌ [Secrets] Критические ошибки конфигурации секретов:");
      for (const e of errors) {
        console.error(`   - ${e}`);
      }
      throw new Error("Некорректная конфигурация секретов для production");
    }

    const mode = this.isProduction() ? "production" : "development";
    console.log(
      `🔐 [Secrets] Загружены секреты (${mode}): ` +
        `JWT=${SecretsManager.mask(this.get("JWT_SECRET"))}, ` +
        `ENC=${this.has("NOTES_ENCRYPTION_KEY") ? "задан" : "dev-производный"}, ` +
        `API_KEY=${SecretsManager.mask(this.get("API_KEY"))}`
    );
  }
}

export const secrets = new SecretsManager();
