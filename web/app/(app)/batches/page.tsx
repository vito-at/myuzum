"use client";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import { Empty, ErrorBox, Modal, Notice, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { d, money, num, todayTashkent } from "@/lib/format";

type Item = { id?: number; sku_id: number; title?: string | null; sku_title?: string | null; qty: number; unit_cost_uzs: number; unit_extra_uzs?: number; landed_unit_cost?: number; qty_remaining?: number };
type Batch = { id: number; title: string; arrived_at: string; extra_cost_uzs: number; notes: string | null; items: Item[]; total_qty: number; remaining_qty: number; total_cost: number };
type SkuOpt = { id: number; shop_name: string; title: string | null; sku_title: string; article: string | null };

type Draft = { id?: number; title: string; arrived_at: string; extra_cost_uzs: string; notes: string; items: { sku_id: number; label: string; qty: string; unit_cost_uzs: string }[] };

const emptyDraft = (): Draft => ({ title: "", arrived_at: todayTashkent(), extra_cost_uzs: "", notes: "", items: [] });
const toInt = (s: string) => Number(String(s).replace(/\s/g, "")) || 0;

function SkuPicker({ onPick }: { onPick: (s: SkuOpt) => void }) {
  const [q, setQ] = useState("");
  const [opts, setOpts] = useState<SkuOpt[]>([]);
  useEffect(() => {
    const t = setTimeout(() => { api<SkuOpt[]>(`/skus${qs({ q })}`).then(setOpts).catch(() => {}); }, 250);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div>
      <input className="input" placeholder="Найти товар: название, артикул, штрихкод" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="mt-1 max-h-48 overflow-y-auto rounded-lg border border-slate-200">
        {opts.length === 0 ? <Empty>Ничего не найдено. Сначала синхронизируйте товары.</Empty> : opts.slice(0, 50).map((o) => (
          <button key={o.id} type="button" onClick={() => onPick(o)} className="block w-full border-b border-slate-100 px-3 py-2 text-left text-sm hover:bg-brand-50">
            <div className="line-clamp-1">{o.title}</div>
            <div className="text-xs text-slate-500">{o.sku_title}{o.article ? ` · ${o.article}` : ""} · {o.shop_name}</div>
          </button>
        ))}
      </div>
    </div>
  );
}

export default function BatchesPage() {
  const { isOwner } = useApp();
  const [batches, setBatches] = useState<Batch[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const load = useCallback(() => api<Batch[]>("/batches").then(setBatches).catch((e) => setError(e.message)), []);
  useEffect(() => { if (isOwner) load(); }, [isOwner, load]);

  if (!isOwner) return <Notice>Раздел доступен только владельцу.</Notice>;

  function edit(b: Batch) {
    setFormError(null);
    setDraft({
      id: b.id, title: b.title, arrived_at: b.arrived_at, extra_cost_uzs: b.extra_cost_uzs ? String(b.extra_cost_uzs) : "", notes: b.notes || "",
      items: b.items.map((i) => ({ sku_id: i.sku_id, label: `${i.title ?? ""} · ${i.sku_title ?? ""}`, qty: String(i.qty), unit_cost_uzs: String(i.unit_cost_uzs) })),
    });
  }

  async function save() {
    if (!draft) return;
    setSaving(true);
    setFormError(null);
    try {
      const body = {
        title: draft.title.trim(), arrived_at: draft.arrived_at, extra_cost_uzs: toInt(draft.extra_cost_uzs), notes: draft.notes || null,
        items: draft.items.map((i) => ({ sku_id: i.sku_id, qty: toInt(i.qty), unit_cost_uzs: toInt(i.unit_cost_uzs) })),
      };
      if (!body.title) throw new Error("Укажите название партии");
      if (!body.items.length) throw new Error("Добавьте хотя бы один товар");
      if (body.items.some((i) => i.qty <= 0)) throw new Error("Количество должно быть больше нуля");
      await api(draft.id ? `/batches/${draft.id}` : "/batches", { method: draft.id ? "PUT" : "POST", json: body });
      setDraft(null);
      await load();
    } catch (e) {
      setFormError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove(b: Batch) {
    if (!confirm(`Удалить партию «${b.title}»? Себестоимость продаж будет пересчитана.`)) return;
    await api(`/batches/${b.id}`, { method: "DELETE" });
    await load();
  }

  const totalQty = draft ? draft.items.reduce((a, i) => a + toInt(i.qty), 0) : 0;
  const extraPerUnit = draft && totalQty ? Math.floor(toInt(draft.extra_cost_uzs) / totalQty) : 0;

  return (
    <div className="space-y-4">
      <PageTitle title="Партии и себестоимость">
        <button className="btn-primary" onClick={() => { setFormError(null); setDraft(emptyDraft()); }}>+ Новая партия</button>
      </PageTitle>
      <Notice tone="info">
        Себестоимость считается по FIFO: продажи списывают товар из самых ранних партий. Для товара, который уже лежал на складе до начала учёта,
        создайте партию «Начальный остаток» с ранней датой.
      </Notice>
      <ErrorBox error={error} />
      {!batches ? <Spinner /> : !batches.length ? <div className="card"><Empty>Партий пока нет</Empty></div> : (
        <div className="space-y-3">
          {batches.map((b) => (
            <div key={b.id} className="card">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="font-semibold">{b.title}</div>
                  <div className="text-xs text-slate-500">Поступила {d(b.arrived_at)} · {num(b.total_qty)} шт. · осталось {num(b.remaining_qty)} шт. · сумма {money(b.total_cost)}{b.extra_cost_uzs ? ` · доп. расходы ${money(b.extra_cost_uzs)}` : ""}</div>
                  {b.notes && <div className="mt-1 text-xs text-slate-500">{b.notes}</div>}
                </div>
                <div className="flex gap-2"><button className="btn-ghost" onClick={() => edit(b)}>Изменить</button><button className="btn-danger" onClick={() => remove(b)}>Удалить</button></div>
              </div>
              <div className="mt-3 overflow-x-auto">
                <table className="tbl">
                  <thead><tr><th>Товар</th><th className="num">Кол-во</th><th className="num">Закупка/шт</th><th className="num">Доп./шт</th><th className="num">Себест./шт</th><th className="num">Остаток</th></tr></thead>
                  <tbody>
                    {b.items.map((i) => (
                      <tr key={i.id}>
                        <td><div className="line-clamp-1">{i.title}</div><div className="text-xs text-slate-500">{i.sku_title}</div></td>
                        <td className="num">{num(i.qty)}</td>
                        <td className="num">{money(i.unit_cost_uzs, false)}</td>
                        <td className="num">{money(i.unit_extra_uzs, false)}</td>
                        <td className="num font-medium">{money(i.landed_unit_cost, false)}</td>
                        <td className="num">{num(i.qty_remaining)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={!!draft} onClose={() => setDraft(null)} title={draft?.id ? "Изменить партию" : "Новая партия"} wide>
        {draft && (
          <div className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div><label className="label">Название</label><input className="input" value={draft.title} placeholder="Партия из Китая №5" onChange={(e) => setDraft({ ...draft, title: e.target.value })} /></div>
              <div><label className="label">Дата поступления</label><input type="date" className="input" value={draft.arrived_at} onChange={(e) => setDraft({ ...draft, arrived_at: e.target.value })} /></div>
              <div>
                <label className="label">Доп. расходы на всю партию, сум (доставка, таможня…)</label>
                <input className="input" inputMode="numeric" value={draft.extra_cost_uzs} onChange={(e) => setDraft({ ...draft, extra_cost_uzs: e.target.value })} />
                {extraPerUnit > 0 && <div className="mt-1 text-xs text-slate-500">≈ {money(extraPerUnit)} на 1 шт.</div>}
              </div>
              <div><label className="label">Комментарий</label><input className="input" value={draft.notes} onChange={(e) => setDraft({ ...draft, notes: e.target.value })} /></div>
            </div>

            <div>
              <div className="label">Товары в партии</div>
              {draft.items.length > 0 && (
                <div className="mb-2 space-y-2">
                  {draft.items.map((it, idx) => (
                    <div key={idx} className="grid grid-cols-12 items-end gap-2 rounded-lg border border-slate-200 p-2">
                      <div className="col-span-12 text-sm sm:col-span-5">{it.label}</div>
                      <div className="col-span-4 sm:col-span-2"><label className="label">Шт.</label><input className="input" inputMode="numeric" value={it.qty} onChange={(e) => { const items = [...draft.items]; items[idx] = { ...it, qty: e.target.value }; setDraft({ ...draft, items }); }} /></div>
                      <div className="col-span-6 sm:col-span-4"><label className="label">Цена за 1 шт., сум</label><input className="input" inputMode="numeric" value={it.unit_cost_uzs} onChange={(e) => { const items = [...draft.items]; items[idx] = { ...it, unit_cost_uzs: e.target.value }; setDraft({ ...draft, items }); }} /></div>
                      <div className="col-span-2 sm:col-span-1"><button className="btn-danger w-full" onClick={() => setDraft({ ...draft, items: draft.items.filter((_, i) => i !== idx) })} aria-label="Убрать">✕</button></div>
                    </div>
                  ))}
                </div>
              )}
              <SkuPicker onPick={(s) => {
                if (draft.items.some((i) => i.sku_id === s.id)) return;
                setDraft({ ...draft, items: [...draft.items, { sku_id: s.id, label: `${s.title ?? ""} · ${s.sku_title} (${s.shop_name})`, qty: "", unit_cost_uzs: "" }] });
              }} />
            </div>
            <ErrorBox error={formError} />
            <div className="flex justify-end gap-2">
              <button className="btn-ghost" onClick={() => setDraft(null)}>Отмена</button>
              <button className="btn-primary" disabled={saving} onClick={save}>{saving ? "Сохраняем…" : "Сохранить"}</button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
