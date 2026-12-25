import fetch from "node-fetch";

const API_URL = "http://localhost:3000/api/external/notes";

async function sendTestNote() {
  const note = {
    telegramId: "123456789", // Replace with your actual Telegram ID after logging in
    content: "This is a test note from an external service. It should appear in the Notes Hub under the 'Testing' category.",
    categoryName: "Testing",
    source: "Test Script",
    externalId: `test-${Date.now()}`
  };

  try {
    const response = await fetch(API_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(note)
    });

    if (response.ok) {
      console.log("Note sent successfully!");
    } else {
      const error = await response.json();
      console.error("Failed to send note:", error);
    }
  } catch (error) {
    console.error("Error:", error);
  }
}

sendTestNote();
