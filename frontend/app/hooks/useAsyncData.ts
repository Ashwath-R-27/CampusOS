"use client";

import { useCallback, useEffect, useState } from "react";
import type { DataStatus, ServicePayload } from "~/types";

export interface AsyncDataState<T, P extends ServicePayload<T> = ServicePayload<T>> {
  loading: boolean;
  status: DataStatus;
  data: T | null;
  payload: P | null;
  message?: string;
  error: string | null;
  retry: () => void;
}

export function useAsyncData<P extends ServicePayload<unknown>>(
  fetcher: () => Promise<P>,
  deps: readonly unknown[] = []
): AsyncDataState<P["data"], P> {
  const [loading, setLoading] = useState<boolean>(true);
  const [status, setStatus] = useState<DataStatus>("ready");
  const [data, setData] = useState<P["data"] | null>(null);
  const [payload, setPayload] = useState<P | null>(null);
  const [message, setMessage] = useState<string | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState<number>(0);

  const retry = useCallback(() => {
    setVersion((v) => v + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;

    async function run() {
      setLoading(true);
      setError(null);
      try {
        const result = await fetcher();
        if (cancelled) return;
        setPayload(result);
        setStatus(result.status);
        setData(result.data);
        setMessage(result.message);
        if (result.status === "error") {
          setError(result.message ?? "Unable to load data.");
        }
      } catch (err) {
        if (cancelled) return;
        setPayload(null);
        setStatus("error");
        setError(err instanceof Error ? err.message : "Something went wrong while loading data.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void run();

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, ...deps]);

  return { loading, status, data, payload, message, error, retry };
}
