import pg from "pg";
import dotenv from "dotenv";

dotenv.config();

const { Pool } = pg;
const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
});

async function main() {
  const categories = [
    "Inbox",
    "Ideas",
    "Work",
    "Personal",
    "Archive",
    "Important",
    "Reading List",
    "Resources"
  ];

  console.log("Seeding categories...");

  const client = await pool.connect();
  try {
    for (const name of categories) {
      await client.query(
        "INSERT INTO categories (name) VALUES ($1) ON CONFLICT (name) DO NOTHING",
        [name]
      );
    }
    console.log("Seeding complete.");
  } catch (err) {
    console.error("Error seeding categories:", err);
  } finally {
    client.release();
    await pool.end();
  }
}

main();
