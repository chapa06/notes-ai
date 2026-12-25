import crypto from "crypto";

const jwtSecret = crypto.randomBytes(48).toString("base64url");
const encryptionKey = crypto.randomBytes(32).toString("hex");
const apiKey = crypto.randomBytes(24).toString("base64url");

console.log("# Добавьте эти значения в корневой .env (API_KEY продублируйте в telegram-bot/.env)");
console.log(`JWT_SECRET=${jwtSecret}`);
console.log(`NOTES_ENCRYPTION_KEY=${encryptionKey}`);
console.log(`API_KEY=${apiKey}`);
