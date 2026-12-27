export type LoanType = "RETAIL" | "COMMERCIAL";
export type Dataset = "credits" | "payments";
export type Severity = "ERROR" | "WARNING";
export type Session = { key: string; tenant: string };
export type Scope = Session & { loanType: LoanType };
export type Cell = string | number | boolean | null;

export type SyncRun = {
  sync_id: string;
  trigger: "manual" | "poll";
  status: "queued" | "fetching" | "validating" | "loading" | "succeeded" | "no_change" | "rejected" | "failed";
  bank_version: number | null;
  credit_rows: number | null;
  payment_rows: number | null;
  error_count: number;
  warning_count: number;
  failure_code: string | null;
  queued_at: string;
  finished_at: string | null;
};
export type Snapshot = { version: number; credit_rows: number; payment_rows: number; loaded_at: string };
export type SyncList = { active: Snapshot | null; syncs: SyncRun[] };
export type DataPage = {
  snapshot_version: number | null;
  total_rows: number;
  columns: string[];
  rows: Record<string, Cell>[];
  next_cursor: string | null;
};
export type ProfileColumn = {
  column_name: string;
  role: "numeric" | "date" | "categorical" | "identifier";
  null_ratio: number;
  distinct_count: number | null;
  min_value: string | null;
  max_value: string | null;
  avg_value: string | null;
  stddev_value: string | null;
  top_value: string | null;
  top_count: number | null;
};
export type Profile = { snapshot_version: number | null; row_count: number; columns: ProfileColumn[] };
export type IssueCount = { dataset: Dataset; severity: Severity; code: string; total: number };
export type Issue = {
  dataset: Dataset;
  severity: Severity;
  code: string;
  line: number | null;
  column_name: string | null;
  raw_value: string | null;
  message: string;
};
export type Validation = { sync: SyncRun | null; active: Snapshot | null; counts: IssueCount[]; issues: Issue[] };
export type Mapping = { field: string; raw_value: string; code: string; model: string; created_at: string };
export type Portfolio = {
  snapshot_version: number | null;
  credit_count: number;
  total_balance: string;
  wac: string | null;
  wam_days: string | null;
  reference_date: string | null;
  delinquency: { bucket: string; credits: number; balance: string }[];
  ratings: { rating: string | null; credits: number; balance: string }[];
  principal_by_month: { month: string; principal: string; installments: number }[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(MESSAGES[code] ?? `Beklenmeyen bir hata oluştu (${code}).`);
  }
}

const MESSAGES: Record<string, string> = {
  UNAUTHENTICATED: "API key geçersiz.",
  FORBIDDEN: "Bu key'in istenen bankaya erişimi yok.",
  DATA_CHANGED: "Bu sırada yeni bir sürüm yüklendi. İlk sayfaya dönüldü.",
  MISSING_FILE: "Tam yükleme için iki dosya da gerekli; kısmi yükleme için en az biri.",
  FILE_TOO_LARGE: "Bir dosya en çok 250 MB olabilir.",
  BANK_REJECTED_FILE: "Banka dosyayı kabul etmedi. Kısmi yüklemede kolonlar mevcut dosyayla aynı olmalı.",
  BANK_UNREACHABLE: "Banka servisine ulaşılamadı.",
  NETWORK: "Sunucuya ulaşılamadı.",
};

/** The key travels only in a header, never in a URL. */
export async function request<T>(key: string, path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers: { "X-API-Key": key } });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "NETWORK");
  }
  return parse(response.status, await response.text());
}

export function scoped(scope: Scope, path: string, params: Record<string, string> = {}): string {
  return `${path}?${new URLSearchParams({ tenant_id: scope.tenant, loan_type: scope.loanType, ...params })}`;
}

export function startSync(scope: Scope): Promise<SyncRun> {
  const body = JSON.stringify({ tenant_id: scope.tenant, loan_type: scope.loanType });
  return request(scope.key, "/api/sync", { method: "POST", body });
}

/** XMLHttpRequest, because fetch cannot report upload progress. */
export function upload(
  scope: Scope,
  mode: "full" | "update",
  files: Partial<Record<Dataset, File>>,
  onProgress: (ratio: number) => void,
): Promise<{ version: number; rows: Record<Dataset, number> }> {
  const form = new FormData();
  form.set("tenant_id", scope.tenant);
  form.set("loan_type", scope.loanType);
  form.set("mode", mode);
  for (const [name, file] of Object.entries(files)) form.set(name, file);
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload");
    xhr.setRequestHeader("X-API-Key", scope.key);
    xhr.upload.onprogress = (event) => event.lengthComputable && onProgress(event.loaded / event.total);
    xhr.onerror = () => reject(new ApiError(0, "NETWORK"));
    xhr.onload = () => {
      try {
        resolve(parse(xhr.status, xhr.responseText));
      } catch (error) {
        reject(error);
      }
    };
    xhr.send(form);
  });
}

function parse<T>(status: number, text: string): T {
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    throw new ApiError(status, status === 413 ? "FILE_TOO_LARGE" : `HTTP_${status}`);
  }
  if (status >= 400) throw new ApiError(status, (body as { error?: { code?: string } }).error?.code ?? `HTTP_${status}`);
  return body as T;
}
