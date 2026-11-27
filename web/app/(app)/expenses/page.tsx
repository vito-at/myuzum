"use client";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import { PeriodFilter } from "@/components/Filters";
import { Empty, ErrorBox, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { d, money, todayTashkent } from "@/lib/format";

type Expense = { id: number; spent_on: string; category: string; category_label: string; amount_uzs: number; shop_id: number | null; comment: string | null };
type Cat = { key: string; label: string };

export default function ExpensesPage() {
  const { filter, shops } = useApp();
  const [rows, setRows] = useState<Expense[] | null>(null);
  const [cats, setCats] = useState<Cat[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ spent_on: todayTashkent(), category: "ads_instagram", amount: "", shop_id: "", comment: "" });
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => api<Expense[]>(`/expenses${qs({ date_from: filter.from, date_to: filter.to })}`).then(setRows).catch((e) => setError(e.message)), [filter.from, filter.to]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { api<Cat[]>("/expenses/categories").then(setCats).catch(() => {}); }, []);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await api("/expenses", { method: "POST", json: {
        spent_on: form.spent_on, category: form.category, amount_uzs: Number(form.amount.replace(/\s/g, "")),
        shop_id: form.shop_id ? Number(form.shop_id) : null, comment: form.comment || null } });
      setForm({ ...form, amount: "", comment: "" });
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove(id: number) {
    if (!confirm("Удалить расход?")) return;
    await api(`/expenses/${id}`, { method: "DELETE" });
    await load();
  }

  const total = (rows || []).reduce((a, r) => a + r.amount_uzs, 0);
  const shopName = (id: number | null) => (id ? shops.find((s) => s.id === id)?.name ?? "—" : "Все магазины");

  return (
    <div className="space-y-4">
      <PageTitle title="Ручные расходы"><PeriodFilter /></PageTitle>
      <form onSubmit={add} className="card grid gap-3 sm:grid-cols-6">
        <div className="sm:col-span-1"><label className="label">Дата</label><input type="date" className="input" value={form.spent_on} onChange={(e) => setForm({ ...form, spent_on: e.target.value })} required /></div>
        <div className="sm:col-span-1"><label className="label">Категория</label>
          <select className="input" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>{cats.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}</select></div>
        <div className="sm:col-span-1"><label className="label">Сумма, сум</label><input className="input" inputMode="numeric" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} required /></div>
        <div className="sm:col-span-1"><label className="label">Магазин</label>
          <select className="input" value={form.shop_id} onChange={(e) => setForm({ ...form, shop_id: e.target.value })}><option value="">Общий</option>{shops.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></div>
        <div className="sm:col-span-1"><label className="label">Комментарий</label><input className="input" value={form.comment} onChange={(e) => setForm({ ...form, comment: e.target.value })} placeholder="Таргет, блогер…" /></div>
        <div className="flex items-end sm:col-span-1"><button className="btn-primary w-full" disabled={saving}>Добавить</button></div>
      </form>
      <ErrorBox error={error} />
      <div className="card overflow-x-auto p-0">
        {!rows ? <Spinner /> : !rows.length ? <Empty>За период расходов нет</Empty> : (
          <table className="tbl">
            <thead><tr><th>Дата</th><th>Категория</th><th>Магазин</th><th>Комментарий</th><th className="num">Сумма</th><th /></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}><td>{d(r.spent_on)}</td><td>{r.category_label}</td><td>{shopName(r.shop_id)}</td><td>{r.comment || "—"}</td>
                  <td className="num">{money(r.amount_uzs, false)}</td><td className="text-right"><button className="text-xs text-red-600" onClick={() => remove(r.id)}>Удалить</button></td></tr>
              ))}
              <tr className="font-semibold"><td colSpan={4}>Итого</td><td className="num">{money(total, false)}</td><td /></tr>
            </tbody>
          </table>
        )}
      </div>
      <p className="text-xs text-slate-400">Расходы Uzum (хранение, продвижение, штрафы) загружаются автоматически и видны на дашборде. Здесь — то, чего нет в Uzum: реклама в Instagram, упаковка и т.п. «Общий» расход учитывается только в отчёте по всем магазинам.</p>
    </div>
  );
}
