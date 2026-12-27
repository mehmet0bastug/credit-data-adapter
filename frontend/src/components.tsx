import type { ReactNode } from "react";
import type { ApiError, Dataset, SyncRun } from "./api";
import { DATASETS, STATUSES } from "./labels";
import type { Loaded } from "./useApi";

/** Loading, error and empty state in one place, so no page can forget one of them. */
export function Async<T>(props: {
  state: Loaded<T> & { retry: () => void };
  empty: (data: T) => boolean;
  emptyText: string;
  children: (data: T) => ReactNode;
}) {
  const { data, error, retry } = props.state;
  if (error) return <Failure error={error} retry={retry} />;
  if (data === null) return <p className="note" role="status">Yükleniyor…</p>;
  if (props.empty(data)) return <p className="note">{props.emptyText}</p>;
  return <>{props.children(data)}</>;
}

export function Failure({ error, retry }: { error: ApiError; retry?: () => void }) {
  return (
    <div className="alert bad" role="alert">
      <span>✕ {error.message}</span>
      {retry && <button onClick={retry}>Tekrar dene</button>}
    </div>
  );
}

const ICONS = { good: "✓", bad: "✕", warn: "!", busy: "…", idle: "–" };

export function Status({ status }: { status: SyncRun["status"] }) {
  const { label, tone } = STATUSES[status];
  return (
    <span className={`status ${tone}`}>
      <i aria-hidden="true">{ICONS[tone]}</i>
      {label}
    </span>
  );
}

export function Choice<T extends string>(props: {
  label: string;
  options: Record<T, string>;
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div className="choice" role="group" aria-label={props.label}>
      {(Object.keys(props.options) as T[]).map((option) => (
        <button key={option} aria-pressed={option === props.value} onClick={() => props.onChange(option)}>
          {props.options[option]}
        </button>
      ))}
    </div>
  );
}

export function DatasetChoice({ value, onChange }: { value: Dataset; onChange: (value: Dataset) => void }) {
  return <Choice label="Veri kümesi" options={DATASETS} value={value} onChange={onChange} />;
}
