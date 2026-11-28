import { useEffect, useRef, useState } from "react";
import { API } from "./api";
import { useAuth } from "./store";
import type { Frame, SimSummary } from "./types";

export type WsState = "idle" | "connecting" | "open" | "reconnecting" | "closed" | "unauthorized";

export function backoff(attempt: number, base = 500, cap = 10000) {
  return Math.min(cap, base * 2 ** Math.min(attempt, 10));
}

export function wsUrl(path: string, params: Record<string, string | number>) {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const qs = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();
  return `${proto}//${window.location.host}${API}${path}?${qs}`;
}

/**
 * Live simulation stream with automatic reconnection. On reconnect the
 * client resumes with `since=<frames already received>` so no frame is lost
 * or duplicated (the server also drops frames with t <= last sent).
 */
export function useSimulationStream(simId: string | null) {
  const token = useAuth((s) => s.token);
  const [frames, setFrames] = useState<Frame[]>([]);
  const [summary, setSummary] = useState<SimSummary | null>(null);
  const [state, setState] = useState<WsState>("idle");
  const framesRef = useRef<Frame[]>([]);

  useEffect(() => {
    framesRef.current = [];
    setFrames([]);
    setSummary(null);
    if (!simId || !token) {
      setState("idle");
      return;
    }
    let ws: WebSocket | null = null;
    let attempt = 0;
    let stopped = false;
    let timer: number | undefined;
    let flush: number | undefined;

    const scheduleFlush = () => {
      if (flush !== undefined) return;
      flush = window.setTimeout(() => {
        flush = undefined;
        setFrames(framesRef.current.slice());
      }, 50);
    };

    const connect = () => {
      setState(attempt === 0 ? "connecting" : "reconnecting");
      ws = new WebSocket(wsUrl(`/ws/simulations/${simId}`, { token, since: framesRef.current.length }));
      ws.onopen = () => {
        attempt = 0;
        setState("open");
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "frame") {
          const f: Frame = msg.frame;
          const last = framesRef.current[framesRef.current.length - 1];
          if (!last || f.t > last.t) {
            framesRef.current.push(f);
            scheduleFlush();
          }
        } else if (msg.type === "hello" || msg.type === "finished") {
          setSummary(msg.summary);
        } else if (msg.type === "status") {
          setSummary((s) => (s ? { ...s, status: msg.status, error: msg.error ?? s.error } : s));
        }
      };
      ws.onclose = (ev) => {
        if (stopped) return;
        if (ev.code === 4401 || ev.code === 4404) {
          setState("unauthorized");
          return;
        }
        attempt += 1;
        setState("reconnecting");
        timer = window.setTimeout(connect, backoff(attempt));
      };
    };
    connect();
    return () => {
      stopped = true;
      if (timer) window.clearTimeout(timer);
      if (flush) window.clearTimeout(flush);
      ws?.close();
      setState("closed");
    };
  }, [simId, token]);

  return { frames, summary, state };
}
