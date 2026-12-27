import type { Portfolio, Scope, SyncList } from "../api";
import { scoped } from "../api";
import { BarFigure } from "../BarFigure";
import { Async } from "../components";
import { formatCompact, formatCount, formatDate, formatMoment, formatMonth, formatNumber, formatPercent } from "../format";
import { useApi } from "../useApi";

export function Overview({ scope, syncs }: { scope: Scope; syncs: SyncList }) {
  const state = useApi<Portfolio>(scope.key, scoped(scope, "/api/portfolio"), syncs.active?.version);
  return (
    <Async
      state={state}
      empty={(data) => data.credit_count === 0}
      emptyText="Bu kredi tipi için henüz yüklenmiş veri yok. “Yükle ve senkronize et” sekmesinden başlayın."
    >
      {(data) => (
        <>
          <dl className="tiles">
            <Tile label="Toplam kalan bakiye" value={formatCompact(data.total_balance)} note={formatCount(data.total_balance)} />
            <Tile label="Kredi sayısı" value={formatCount(data.credit_count)} note="Aktif sürümdeki krediler" />
            <Tile
              label="Ağırlıklı ortalama faiz (WAC)"
              value={data.wac === null ? "–" : formatPercent(data.wac)}
              note="Bakiye ağırlıklı"
            />
            <Tile
              label="Ağırlıklı ortalama vade (WAM)"
              value={data.wam_days === null ? "–" : `${formatCount(data.wam_days)} gün`}
              note={data.reference_date ? `${formatDate(data.reference_date)} tarihine göre` : ""}
            />
          </dl>
          {syncs.active && (
            <p className="note">
              Gösterilen sürüm v{syncs.active.version}, {formatMoment(syncs.active.loaded_at)} tarihinde yüklendi.
            </p>
          )}
          <div className="figures">
            <BarFigure
              title="Aylara göre kalan anapara"
              note="Açık taksitlerin planlanan tarihine göre, tutar"
              headers={["Ay", "Kalan anapara", "Taksit"]}
              rows={data.principal_by_month.map((row) => ({
                name: formatMonth(row.month),
                value: Number(row.principal),
                detail: [formatNumber(row.principal), formatCount(row.installments)],
              }))}
            />
            <Delinquency rows={data.delinquency} total={data.credit_count} />
            <BarFigure
              title="İç rating dağılımı"
              note="Kalan bakiye, tutar"
              headers={["Rating", "Kalan bakiye", "Kredi"]}
              rows={data.ratings.map((row) => ({
                name: row.rating ?? "Boş",
                value: Number(row.balance),
                detail: [formatNumber(row.balance), formatCount(row.credits)],
              }))}
            />
          </div>
        </>
      )}
    </Async>
  );
}

function Tile({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        <strong>{value}</strong>
        <span>{note}</span>
      </dd>
    </div>
  );
}

function Delinquency({ rows, total }: { rows: Portfolio["delinquency"]; total: number }) {
  if (rows[0]?.credits === total) {
    return (
      <figure className="panel">
        <figcaption>
          <h2>Gecikme dağılımı</h2>
        </figcaption>
        <p className="statement">{formatCount(total)} kredinin hiçbirinde gecikme yok.</p>
      </figure>
    );
  }
  return (
    <BarFigure
      title="Gecikme dağılımı"
      note="Gecikme gününe göre kredi sayısı"
      headers={["Gün", "Kredi", "Kalan bakiye"]}
      labels
      rows={rows.map((row) => ({
        name: row.bucket.replace("-", "–"),
        value: row.credits,
        detail: [formatCount(row.credits), formatNumber(row.balance)],
      }))}
    />
  );
}
