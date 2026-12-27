import { useState } from "react";
import { ApiError, type Dataset, type Scope, startSync, type SyncList, upload } from "../api";
import { Choice, Failure, Status } from "../components";
import { formatCount, formatMoment } from "../format";
import { DATASETS, FAILURES } from "../labels";

type Props = { scope: Scope; syncs: SyncList; refresh: () => void; showReport: (syncId: string) => void };
const MODES = { full: "Tam yükleme", update: "Kısmi güncelleme" };

export function Upload({ scope, syncs, refresh, showReport }: Props) {
  const [mode, setMode] = useState<keyof typeof MODES>("full");
  const [files, setFiles] = useState<Partial<Record<Dataset, File>>>({});
  const [progress, setProgress] = useState<number | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [formId, setFormId] = useState(0); // a new key empties the file inputs
  const running = syncs.syncs.find((run) => run.finished_at === null);
  const ready = mode === "full" ? files.credits && files.payments : files.credits || files.payments;

  async function attempt(action: () => Promise<void>) {
    setError(null);
    setResult(null);
    try {
      await action();
    } catch (problem) {
      setError(problem instanceof ApiError ? problem : new ApiError(0, "NETWORK"));
    }
  }

  const send = () =>
    attempt(async () => {
      setProgress(0);
      try {
        const { version, rows } = await upload(scope, mode, files, setProgress);
        setResult(
          `Banka v${version} sürümünü aldı: ${formatCount(rows.credits)} kredi, ${formatCount(rows.payments)} ödeme satırı. ` +
            "Kısa süre içinde kendiliğinden çekilir; beklemek istemezseniz şimdi senkronize edin.",
        );
        setFiles({});
        setFormId((id) => id + 1);
      } finally {
        setProgress(null);
      }
    });

  const sync = () =>
    attempt(async () => {
      await startSync(scope);
      refresh();
    });

  return (
    <>
      <div className="split">
        <section className="panel">
          <h2>1. Bankaya dosya yükle</h2>
          <Choice label="Yükleme türü" options={MODES} value={mode} onChange={setMode} />
          <p className="note">
            {mode === "full"
              ? "İki dosya birlikte yeni sürümü oluşturur ve eskisinin yerine geçer."
              : "Yalnızca gönderilen satırlar güncellenir veya eklenir; tek dosya yeter."}
          </p>
          <div key={formId}>
            {(Object.keys(DATASETS) as Dataset[]).map((name) => (
              <label key={name} className="field">
                {DATASETS[name]} (CSV, en çok 250 MB)
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(event) => setFiles({ ...files, [name]: event.target.files?.[0] })}
                />
              </label>
            ))}
          </div>
          <button className="primary" disabled={!ready || progress !== null} onClick={send}>
            {progress === null ? "Yükle" : "Yükleniyor…"}
          </button>
          {progress !== null && (
            <p className="note" role="status">
              <progress value={progress} max={1} />{" "}
              {progress < 1 ? `%${Math.round(progress * 100)}` : "Dosyalar bankaya aktarılıyor…"}
            </p>
          )}
        </section>
        <section className="panel">
          <h2>2. Senkronize et</h2>
          <p className="note">Bankadaki en yeni sürüm çekilir ve doğrulanır. Hata varsa mevcut veri değişmez.</p>
          <button className="primary" disabled={running !== undefined} onClick={sync}>
            {running ? "Senkronizasyon sürüyor" : "Şimdi senkronize et"}
          </button>
          <p aria-live="polite">{syncs.syncs[0] && <Status status={syncs.syncs[0].status} />}</p>
        </section>
      </div>
      {result && <div className="alert good" role="status">✓ {result}</div>}
      {error && <Failure error={error} />}

      <h2>Geçmiş</h2>
      {syncs.syncs.length === 0 ? (
        <p className="note">Henüz senkronizasyon yapılmadı.</p>
      ) : (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Başlangıç</th>
                <th>Durum</th>
                <th className="num">Sürüm</th>
                <th className="num">Kredi</th>
                <th className="num">Ödeme</th>
                <th className="num">Hata</th>
                <th className="num">Uyarı</th>
                <th>Tetikleyen</th>
                <th>Rapor</th>
              </tr>
            </thead>
            <tbody>
              {syncs.syncs.map((run) => (
                <tr key={run.sync_id}>
                  <td>{formatMoment(run.queued_at)}</td>
                  <td>
                    <Status status={run.status} />
                    {run.failure_code && <small>{FAILURES[run.failure_code] ?? run.failure_code}</small>}
                  </td>
                  <td className="num">{run.bank_version === null ? "–" : `v${run.bank_version}`}</td>
                  <td className="num">{run.credit_rows === null ? "–" : formatCount(run.credit_rows)}</td>
                  <td className="num">{run.payment_rows === null ? "–" : formatCount(run.payment_rows)}</td>
                  <td className="num">{formatCount(run.error_count)}</td>
                  <td className="num">{formatCount(run.warning_count)}</td>
                  <td>{run.trigger === "poll" ? "Otomatik" : "Elle"}</td>
                  <td>
                    {(run.status === "succeeded" || run.status === "rejected") && (
                      <button className="link" onClick={() => showReport(run.sync_id)}>Raporu gör</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
