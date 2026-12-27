import type { Cell } from "./api";

const LOCALE = "tr-TR";
const whole = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat(LOCALE, { style: "percent", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const compact = new Intl.NumberFormat(LOCALE, { notation: "compact", compactDisplay: "long", maximumFractionDigits: 1 });
const day = new Intl.DateTimeFormat(LOCALE, { dateStyle: "medium", timeZone: "UTC" });
const moment = new Intl.DateTimeFormat(LOCALE, { dateStyle: "medium", timeStyle: "medium" });
const month = new Intl.DateTimeFormat(LOCALE, { month: "short", year: "2-digit", timeZone: "UTC" });

/** Amounts arrive as strings. Intl formats decimal strings exactly, without a detour through floats. */
type Numeric = number | string;
const exact = (value: Numeric) => value as Intl.StringNumericLiteral;

export const formatCount = (value: Numeric) => whole.format(exact(value));
export const formatNumber = (value: Numeric) => decimal.format(exact(value));
export const formatPercent = (value: Numeric) => percent.format(exact(value));
/** "148,6 milyon"; in full below 10.000. Not the short form: there "B" means bin, which reads like billion. */
export const formatCompact = (value: Numeric) => (Number(value) < 10_000 ? formatCount(value) : compact.format(exact(value)));
export const formatDate = (iso: string) => day.format(new Date(`${iso}T00:00:00Z`));
export const formatMoment = (iso: string) => moment.format(new Date(iso));
export const formatMonth = (yearMonth: string) => month.format(new Date(`${yearMonth}-01T00:00:00Z`));

const RATES = new Set(["nominal_interest_rate", "kkdf_rate", "bsmv_rate", "default_probability"]);
const NUMBERS = /(_amount|_balance|_component|_count|_months|_frequency)$|^(remaining_|days_past_due|installment_number)/;

export const isNumeric = (column: string) => RATES.has(column) || NUMBERS.test(column);

export function formatCell(column: string, value: Cell): string {
  if (value === null) return "–";
  if (typeof value === "boolean" || value === "true" || value === "false") return String(value) === "true" ? "Evet" : "Hayır";
  if (RATES.has(column)) return formatPercent(value);
  if (NUMBERS.test(column)) return formatNumber(value);
  if (column.endsWith("_date")) return formatDate(String(value));
  if (value === "ACTIVE") return "Açık";
  if (value === "CLOSED") return "Kapalı";
  return String(value);
}
