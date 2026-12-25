import express from "express";
import { createServer as createViteServer } from "vite";
import path from "path";
import { fileURLToPath } from "url";
import cors from "cors";
import mongoose from "mongoose";
import { MONGODB_URI, PORT, NODE_ENV } from "./config";
import { secrets } from "./lib/secrets";
import authRouter from "./routes/auth";
import categoriesRouter from "./routes/categories";
import notesRouter from "./routes/notes";
import externalRouter from "./routes/external";
import voiceRouter from "./routes/voice";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

async function startServer(): Promise<void> {
  // Validate secrets before connecting to services
  try {
    secrets.validateOnStartup();
  } catch (err) {
    console.error("❌ Secrets validation failed:", (err as Error).message);
    process.exit(1);
  }

  // Connect to MongoDB
  try {
    await mongoose.connect(MONGODB_URI);
    console.log("✅ MongoDB connected");
  } catch (err) {
    console.error("❌ MongoDB connection error:", err);
    process.exit(1);
  }

  const app = express();

  const corsOrigin = process.env.CORS_ORIGIN?.trim();
  app.use(
    cors(
      corsOrigin
        ? { origin: corsOrigin.split(",").map((o) => o.trim()), credentials: true }
        : undefined
    )
  );
  app.use(express.json());

  // API Routes
  app.use(authRouter);
  app.use(categoriesRouter);
  app.use(notesRouter);
  app.use(externalRouter);
  app.use(voiceRouter);

  // Vite Middleware (dev) or static files (production)
  if (NODE_ENV !== "production") {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa",
    });
    app.use(vite.middlewares);
  } else {
    const distPath = path.join(process.cwd(), "dist");
    app.use(express.static(distPath));
    app.get("*", (_req, res) => {
      res.sendFile(path.join(distPath, "index.html"));
    });
  }

  app.listen(PORT, "0.0.0.0", () => {
    console.log(`Server running on http://localhost:${PORT}`);
  });
}

startServer();