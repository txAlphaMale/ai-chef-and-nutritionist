import { useEffect, useState } from "react";
import { api } from "../api";

const POLL_INTERVAL_MS = 2000;

/** What the LLM gateway says about Chef's request while `active` is true:
 * { state: "waiting" | "active" | "busy_other" | "idle" | "unknown",
 *   message, ahead: [{caller, model, phase, seconds}], holder }.
 * "waiting" means another app's request is using the GPU first; "active"
 * means Chef's own request is generating. Polls only while `active`, so an
 * idle app makes no extra calls. null until the first answer. */
export function useLlmStatus(active) {
  const [llm, setLlm] = useState(null);
  useEffect(() => {
    if (!active) {
      setLlm(null);
      return undefined;
    }
    let alive = true;
    async function tick() {
      try {
        const data = await api.get("/system/llm/status");
        if (alive) setLlm(data);
      } catch {
        if (alive) setLlm(null);
      }
    }
    tick();
    const iv = setInterval(tick, POLL_INTERVAL_MS);
    return () => {
      alive = false;
      clearInterval(iv);
    };
  }, [active]);
  return llm;
}
