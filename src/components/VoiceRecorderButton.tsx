import { Mic, Square, X, Loader2 } from "lucide-react";
import type { RecorderState } from "../hooks/useVoiceRecorder";

interface VoiceRecorderButtonProps {
  state: RecorderState;
  elapsedSeconds: number;
  onStart: () => void;
  onStopAndSend: () => void;
  onCancel: () => void;
}

function formatDuration(totalSeconds: number): string {
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function VoiceRecorderButton({
  state,
  elapsedSeconds,
  onStart,
  onStopAndSend,
  onCancel,
}: VoiceRecorderButtonProps) {
  if (state === "processing") {
    return (
      <div className="flex items-center space-x-2 px-3 py-2 rounded-xl bg-primary/10 text-primary text-sm font-medium">
        <Loader2 size={16} className="animate-spin" />
        <span className="hidden sm:inline">Обработка...</span>
      </div>
    );
  }

  if (state === "recording") {
    return (
      <div className="flex items-center space-x-2 px-2.5 py-1.5 rounded-xl bg-danger-light border border-danger/30">
        <span className="w-2.5 h-2.5 rounded-full bg-danger animate-pulse" />
        <span className="text-xs font-mono font-semibold text-danger min-w-[40px]">
          {formatDuration(elapsedSeconds)}
        </span>
        <button
          type="button"
          onClick={onCancel}
          className="p-1 rounded-lg text-text-secondary hover:text-danger hover:bg-white/60 transition-all"
          title="Отменить запись"
        >
          <X size={15} />
        </button>
        <button
          type="button"
          onClick={onStopAndSend}
          className="flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-danger text-white text-xs font-semibold hover:opacity-90 transition-all"
          title="Остановить и сохранить как заметку"
        >
          <Square size={12} fill="currentColor" />
          <span>Готово</span>
        </button>
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={onStart}
      className="flex items-center space-x-2 px-3.5 py-2 rounded-xl bg-primary text-white text-sm font-medium hover:bg-primary-hover shadow-sm shadow-primary/20 transition-all"
      title="Записать голосовую заметку"
    >
      <Mic size={16} />
      <span className="hidden sm:inline">Записать</span>
    </button>
  );
}
