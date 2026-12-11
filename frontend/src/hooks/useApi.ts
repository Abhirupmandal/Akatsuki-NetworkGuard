import { useState, useEffect, useCallback } from 'react';
import mockData from '../data/mock-data.json';
import { getApiUrl } from '../config';

export function useApi<T>(
  endpoint: string,
  mockFallbackKey: string,
  pollIntervalMs?: number
): { data: T | null; loading: boolean; error: Error | null; mutate: () => Promise<void> } {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  const fetchData = useCallback(async (isInitial = false) => {
    if (isInitial) setLoading(true);
    try {
      const response = await fetch(getApiUrl(endpoint));
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }
      const json = await response.json();
      setData(json);
      setError(null);
    } catch (e) {
      setData((mockData as Record<string, any>)[mockFallbackKey] as unknown as T ?? null);
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (isInitial) {
        setLoading(false);
      }
    }
  }, [endpoint, mockFallbackKey]);

  useEffect(() => {
    let active = true;

    const runInitial = async () => {
      if (!active) return;
      await fetchData(true);
    };
    runInitial();

    let intervalId: ReturnType<typeof setInterval> | undefined;
    if (pollIntervalMs) {
      intervalId = setInterval(() => {
        if (active) fetchData(false);
      }, pollIntervalMs);
    }

    return () => {
      active = false;
      if (intervalId) clearInterval(intervalId);
    };
  }, [fetchData, pollIntervalMs]);

  const mutate = useCallback(() => fetchData(false), [fetchData]);

  return { data, loading, error, mutate };
}
