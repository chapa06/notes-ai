import { secrets } from "./lib/secrets";

export const MONGODB_URI = secrets.get("MONGODB_URI");
export const JWT_SECRET = secrets.get("JWT_SECRET");
export const TELEGRAM_BOT_TOKEN = secrets.get("TELEGRAM_BOT_TOKEN");
export const API_KEY = secrets.get("API_KEY");
export const PORT = parseInt(process.env.PORT || "3000", 10);
export const NODE_ENV = process.env.NODE_ENV || "development";

export const OBJECT_ID_REGEX = /^[0-9a-fA-F]{24}$/;