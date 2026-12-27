import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

export function useApi<T = any>(url: string | null, pollMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const alive = useRef(true);
  const load = useCallback(async () => {
    if (!url) return;
    setLoading(true);
    try {
      const d = await api.get<T>(url);
      if (alive.current) {
        setData(d);
        setError(null);
      }
    } catch (e: any) {
      if (alive.current) setError(e.message);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [url]);
  useEffect(() => {
    alive.current = true;
    load();
    let t: any;
    if (pollMs > 0) t = setInterval(load, pollMs);
    return () => {
      alive.current = false;
      if (t) clearInterval(t);
    };
  }, [load, pollMs]);
  return { data, error, loading, reload: load, setData };
}

/** Polls a job until it finishes. */
export function useJob(jobId: number | null) {
  const [job, setJob] = useState<any>(null);
  useEffect(() => {
    if (!jobId) return;
    let stop = false;
    const tick = async () => {
      try {
        const j = await api.get(`/api/jobs/${jobId}`);
        if (!stop) setJob(j);
        if (!stop && (j.status === "queued" || j.status === "running")) setTimeout(tick, 1200);
      } catch {
        if (!stop) setTimeout(tick, 3000);
      }
    };
    tick();
    return () => {
      stop = true;
    };
  }, [jobId]);
  return job;
}
