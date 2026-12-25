import { useState, useRef, useEffect, useCallback } from "react";
import { uploadVoiceNote } from "../lib/api";
import type { Note } from "../types";

export type RecorderState = "idle" | "recording" | "processing";

function pickMimeType(): string {
  if (typeof MediaRecorder === "undefined") return "";
  const preferred = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/ogg;codecs=opus",
    "audio/mp4",
  ];
  return preferred.find((type) => MediaRecorder.isTypeSupported(type)) || "";
}

interface UseVoiceRecorderOptions {
  categoryId?: string | null;
  onSuccess: (note: Note) => void;
  onError: (message: string) => void;
}

export function useVoiceRecorder({ categoryId, onSuccess, onError }: UseVoiceRecorderOptions) {
  const [state, setState] = useState<RecorderState>("idle");
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const cancelledRef = useRef(false);

  const cleanup = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    mediaRecorderRef.current = null;
    chunksRef.current = [];
    setElapsedSeconds(0);
  }, []);

  useEffect(() => {
    return () => {
      cancelledRef.current = true;
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
        mediaRecorderRef.current.stop();
      }
      cleanup();
    };
  }, [cleanup]);

  const startRecording = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      onError("Браузер не поддерживает запись аудио");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      cancelledRef.current = false;

      const mimeType = pickMimeType();
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          chunksRef.current.push(event.data);
        }
      };

      recorder.onstop = async () => {
        const wasCancelled = cancelledRef.current;
        const blobType = recorder.mimeType || mimeType || "audio/webm";
        const blob = new Blob(chunksRef.current, { type: blobType });
        cleanup();

        if (wasCancelled) {
          setState("idle");
          return;
        }

        if (blob.size === 0) {
          setState("idle");
          onError("Запись получилась пустой");
          return;
        }

        setState("processing");
        try {
          const note = await uploadVoiceNote(blob, categoryId);
          onSuccess(note);
        } catch (err) {
          onError((err as Error).message || "Ошибка обработки голосовой заметки");
        } finally {
          setState("idle");
        }
      };

      mediaRecorderRef.current = recorder;
      recorder.start();
      setState("recording");
      setElapsedSeconds(0);
      timerRef.current = window.setInterval(() => {
        setElapsedSeconds((prev) => prev + 1);
      }, 1000);
    } catch (err) {
      cleanup();
      setState("idle");
      const name = (err as DOMException)?.name;
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        onError("Нет доступа к микрофону. Разрешите доступ в настройках браузера.");
      } else {
        onError("Не удалось запустить запись с микрофона");
      }
    }
  }, [categoryId, cleanup, onError, onSuccess]);

  const stopAndSend = useCallback(() => {
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      cancelledRef.current = false;
      recorder.stop();
    }
  }, []);

  const cancelRecording = useCallback(() => {
    const recorder = mediaRecorderRef.current;
    cancelledRef.current = true;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    } else {
      cleanup();
      setState("idle");
    }
  }, [cleanup]);

  return { state, elapsedSeconds, startRecording, stopAndSend, cancelRecording };
}
