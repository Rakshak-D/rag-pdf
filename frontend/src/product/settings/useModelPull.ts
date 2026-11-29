import { useCallback, useRef, useState } from "react";
import { api, isAbort } from "../api/client";
import { errorText } from "../format";

export interface PullState {
  name: string;
  status: string;
  fraction: number | null;
  error: string | null;
  done: boolean;
}

/** Download a model through Ollama with streamed progress. */
export function useModelPull(onDone: (name: string) => void) {
  const [pull, setPull] = useState<PullState | null>(null);
  const controller = useRef<AbortController | null>(null);

  const start = useCallback(async (name: string) => {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setPull({ name, status: "Starting download…", fraction: null, error: null, done: false });
    try {
      for await (const event of api.pullModel(name, abort.signal)) {
        if (event.type === "progress") {
          const fraction = event.total && event.completed !== undefined ? event.completed / event.total : null;
          setPull((current) => current && { ...current, status: event.status ?? current.status, fraction: fraction ?? current.fraction });
        } else if (event.type === "error") {
          setPull((current) => current && { ...current, error: event.message || "The download failed." });
          return;
        } else if (event.type === "done") {
          setPull((current) => current && { ...current, done: true, status: "Installed", fraction: 1 });
          onDone(name);
        }
      }
    } catch (error) {
      if (isAbort(error)) setPull(null);
      else setPull((current) => current && { ...current, error: errorText(error) });
    }
  }, [onDone]);

  const cancel = useCallback(() => controller.current?.abort(), []);
  return { pull, start, cancel };
}
