import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { VisionStatus } from "../api/types";
import { useAppData } from "../AppData";

export const VISION_CHANGED = "rag-pdf:vision-changed";

/** Which model would look at a figure, as far as is known without loading anything. */
export function useVision(open: boolean): VisionStatus | null {
  const [vision, setVision] = useState<VisionStatus | null>(null);
  const { status } = useAppData();
  const settings = `${status?.vision_provider?.model ?? status?.chat_model.name ?? ""}|${status?.models.length ?? 0}`;
  // A question about a figure may have tested a model since this was last asked.
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const again = () => setVersion((value) => value + 1);
    window.addEventListener(VISION_CHANGED, again);
    return () => window.removeEventListener(VISION_CHANGED, again);
  }, []);
  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    api.vision().then((value) => { if (active) setVision(value); }).catch(() => undefined);
    return () => { active = false; };
  }, [open, settings, version]);
  return vision;
}
