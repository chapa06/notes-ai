const API_URL = "/api";

export async function apiRequest(endpoint: string, options: RequestInit = {}) {
  const token = localStorage.getItem("notes_hub_token");
  const headers = {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...options.headers,
  };

  const response = await fetch(`${API_URL}${endpoint}`, {
    ...options,
    headers,
  });

  if (response.status === 401 || response.status === 403) {
    localStorage.removeItem("notes_hub_token");
    localStorage.removeItem("notes_hub_user");
    window.location.reload();
    return null;
  }

  if (!response.ok) {
    const error = await response.json().catch(() => ({ error: "Unknown error" }));
    throw new Error(error.error || "Request failed");
  }

  return response.status === 204 ? null : response.json();
}

export async function uploadVoiceNote(blob: Blob, categoryId?: string | null) {
  const token = localStorage.getItem("notes_hub_token");
  const query = categoryId && categoryId !== "none" ? `?categoryId=${encodeURIComponent(categoryId)}` : "";

  const response = await fetch(`${API_URL}/notes/voice${query}`, {
    method: "POST",
    headers: {
      "Content-Type": blob.type || "audio/webm",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: blob,
  });

  if (response.status === 401 || response.status === 403) {
    localStorage.removeItem("notes_hub_token");
    localStorage.removeItem("notes_hub_user");
    window.location.reload();
    return null;
  }

  if (!response.ok) {
    const error = await response.json().catch(() => ({ error: "Ошибка загрузки аудио" }));
    throw new Error(error.error || "Ошибка загрузки аудио");
  }

  return response.json();
}
