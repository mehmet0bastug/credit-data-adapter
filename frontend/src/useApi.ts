import { useEffect, useState } from "react";
import { ApiError, request } from "./api";

export type Loaded<T> = { data: T | null; error: ApiError | null; loading: boolean };

/** Loads `path`, and again whenever `path` or `revision` changes. Keeps the old data on screen meanwhile. */
export function useApi<T>(key: string, path: string, revision: unknown = null): Loaded<T> & { retry: () => void } {
  const [state, setState] = useState<Loaded<T> & { path: string }>({ data: null, error: null, loading: true, path });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    setState((old) => ({ data: old.path === path ? old.data : null, error: null, loading: true, path }));
    request<T>(key, path, { signal: abort.signal }).then(
      (data) => setState({ data, error: null, loading: false, path }),
      (error: unknown) => {
        if (abort.signal.aborted) return;
        const known = error instanceof ApiError ? error : new ApiError(0, "NETWORK");
        setState({ data: null, error: known, loading: false, path });
      },
    );
    return () => abort.abort();
  }, [key, path, revision, attempt]);
  // Between a path change and the effect the state still belongs to the old path.
  const current = state.path === path ? state : { data: null, error: null, loading: true };
  return { ...current, retry: () => setAttempt((n) => n + 1) };
}
