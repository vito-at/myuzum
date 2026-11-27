"use client";
import { useApp } from "./AppShell";
import { PRESETS, PresetKey, presetRange } from "@/lib/format";

export function ShopSelect() {
  const { shops, filter, setFilter } = useApp();
  return (
    <select className="input w-auto" value={filter.shopId ?? ""}
      onChange={(e) => setFilter({ shopId: e.target.value ? Number(e.target.value) : null })}>
      <option value="">Все магазины</option>
      {shops.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
    </select>
  );
}

export function PeriodFilter() {
  const { filter, setFilter } = useApp();
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select className="input w-auto" value={filter.preset}
        onChange={(e) => {
          const v = e.target.value as PresetKey | "custom";
          setFilter(v === "custom" ? { preset: "custom" } : { preset: v, ...presetRange(v) });
        }}>
        {PRESETS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
        <option value="custom">Свой период</option>
      </select>
      {filter.preset === "custom" && (
        <>
          <input type="date" className="input w-auto" value={filter.from} max={filter.to}
            onChange={(e) => setFilter({ from: e.target.value })} />
          <span className="text-slate-400">—</span>
          <input type="date" className="input w-auto" value={filter.to} min={filter.from}
            onChange={(e) => setFilter({ to: e.target.value })} />
        </>
      )}
    </div>
  );
}
