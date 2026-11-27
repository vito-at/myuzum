export const TZ = "Asia/Tashkent";

const nf = new Intl.NumberFormat("ru-RU");

export function money(v: number | null | undefined, withUnit = true): string {
  if (v === null || v === undefined) return "—";
  return nf.format(Math.round(v)) + (withUnit ? " сум" : "");
}

export function num(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : nf.format(v);
}

export function compact(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e9) return (v / 1e9).toFixed(1).replace(".0", "") + " млрд";
  if (a >= 1e6) return (v / 1e6).toFixed(1).replace(".0", "") + " млн";
  if (a >= 1e3) return Math.round(v / 1e3) + " тыс";
  return String(v);
}

export function pct(v: number | null | undefined, digits = 1): string {
  return v === null || v === undefined ? "—" : (v * 100).toFixed(digits) + "%";
}

export function delta(cur: number, prev: number): number | null {
  if (!prev) return null;
  return (cur - prev) / Math.abs(prev);
}

export function dt(v: string | null | undefined): string {
  if (!v) return "—";
  return new Date(v).toLocaleString("ru-RU", { timeZone: TZ, day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function d(v: string | null | undefined): string {
  if (!v) return "—";
  const date = v.length === 10 ? new Date(v + "T00:00:00") : new Date(v);
  return date.toLocaleDateString("ru-RU", v.length === 10 ? { day: "2-digit", month: "2-digit", year: "numeric" } : { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" });
}

/** Сегодня по Ташкенту, YYYY-MM-DD */
export function todayTashkent(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(new Date());
}

export function addDays(iso: string, days: number): string {
  const x = new Date(iso + "T00:00:00Z");
  x.setUTCDate(x.getUTCDate() + days);
  return x.toISOString().slice(0, 10);
}

export type PresetKey = "today" | "yesterday" | "7d" | "30d" | "month" | "prev_month" | "90d";

export const PRESETS: { key: PresetKey; label: string }[] = [
  { key: "today", label: "Сегодня" },
  { key: "yesterday", label: "Вчера" },
  { key: "7d", label: "7 дней" },
  { key: "30d", label: "30 дней" },
  { key: "month", label: "Этот месяц" },
  { key: "prev_month", label: "Прошлый месяц" },
  { key: "90d", label: "90 дней" },
];

export function presetRange(key: PresetKey): { from: string; to: string } {
  const t = todayTashkent();
  switch (key) {
    case "today": return { from: t, to: t };
    case "yesterday": { const y = addDays(t, -1); return { from: y, to: y }; }
    case "7d": return { from: addDays(t, -6), to: t };
    case "30d": return { from: addDays(t, -29), to: t };
    case "90d": return { from: addDays(t, -89), to: t };
    case "month": return { from: t.slice(0, 8) + "01", to: t };
    case "prev_month": {
      const first = t.slice(0, 8) + "01";
      const lastPrev = addDays(first, -1);
      return { from: lastPrev.slice(0, 8) + "01", to: lastPrev };
    }
  }
}
