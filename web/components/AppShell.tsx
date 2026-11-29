"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { PresetKey, presetRange } from "@/lib/format";
import { Spinner } from "./ui";

export type User = { id: number; login: string; full_name: string; role: "owner" | "manager" };
export type Shop = { id: number; name: string; uzum_shop_id: number; is_active: boolean };
export type Filter = { shopId: number | null; from: string; to: string; preset: PresetKey | "custom" };

type Ctx = {
  user: User;
  isOwner: boolean;
  shops: Shop[];
  reloadShops: () => Promise<void>;
  filter: Filter;
  setFilter: (f: Partial<Filter>) => void;
};

const AppCtx = createContext<Ctx | null>(null);
export const useApp = () => {
  const c = useContext(AppCtx);
  if (!c) throw new Error("useApp outside AppShell");
  return c;
};

const NAV = [
  { href: "/", label: "Дашборд", icon: "📊" },
  { href: "/stock", label: "Остатки", icon: "📦" },
  { href: "/batches", label: "Партии", icon: "🧾", owner: true },
  { href: "/orders", label: "Заказы", icon: "⚠️" },
  { href: "/supplies", label: "Поставки", icon: "🚚" },
  { href: "/expenses", label: "Расходы", icon: "💸" },
  { href: "/settings", label: "Настройки", icon: "⚙️" },
];

const FILTER_KEY = "myuzum.filter";

function initialFilter(): Filter {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTER_KEY) || "null");
    if (saved && saved.preset && saved.preset !== "custom") return { ...saved, ...presetRange(saved.preset) };
    if (saved && saved.from) return saved;
  } catch {}
  return { shopId: null, preset: "30d", ...presetRange("30d") };
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [shops, setShops] = useState<Shop[]>([]);
  const [filter, setFilterState] = useState<Filter>({ shopId: null, preset: "30d", ...presetRange("30d") });
  const pathname = usePathname();

  const reloadShops = useCallback(async () => setShops(await api<Shop[]>("/shops")), []);

  useEffect(() => {
    setFilterState(initialFilter());
    api<User>("/auth/me").then(setUser).catch(() => {});
    reloadShops().catch(() => {});
  }, [reloadShops]);

  const setFilter = useCallback((f: Partial<Filter>) => {
    setFilterState((prev) => {
      const next = { ...prev, ...f };
      try { localStorage.setItem(FILTER_KEY, JSON.stringify(next)); } catch {}
      return next;
    });
  }, []);

  const value = useMemo(
    () => (user ? { user, isOwner: user.role === "owner", shops, reloadShops, filter, setFilter } : null),
    [user, shops, reloadShops, filter, setFilter],
  );

  if (!value) return <Spinner />;
  const nav = NAV.filter((n) => !n.owner || value.isOwner);

  async function logout() {
    await api("/auth/logout", { method: "POST" });
    window.location.href = "/login";
  }

  return (
    <AppCtx.Provider value={value}>
      <div className="min-h-screen pb-20 md:pb-0 md:pl-56">
        <aside className="fixed inset-y-0 left-0 hidden w-56 flex-col border-r border-slate-200 bg-white md:flex">
          <div className="px-5 py-5">
            <div className="text-lg font-bold text-brand-700">Pixelon</div>
            <div className="text-xs text-slate-500">Учёт продаж Uzum</div>
          </div>
          <nav className="flex-1 space-y-1 px-3">
            {nav.map((n) => (
              <Link key={n.href} href={n.href}
                className={`flex items-center gap-2 rounded-lg px-3 py-2 text-sm ${pathname === n.href ? "bg-brand-50 font-medium text-brand-700" : "text-slate-600 hover:bg-slate-50"}`}>
                <span>{n.icon}</span>{n.label}
              </Link>
            ))}
          </nav>
          <div className="border-t border-slate-200 p-4 text-xs text-slate-500">
            <div className="font-medium text-slate-700">{value.user.full_name || value.user.login}</div>
            <div>{value.isOwner ? "Владелец" : "Менеджер"}</div>
            <button onClick={logout} className="mt-2 text-brand-600 hover:underline">Выйти</button>
          </div>
        </aside>

        <header className="sticky top-0 z-30 flex items-center justify-between border-b border-slate-200 bg-white/90 px-4 py-3 backdrop-blur md:hidden">
          <div className="font-bold text-brand-700">Pixelon</div>
          <button onClick={logout} className="text-xs text-slate-500">Выйти</button>
        </header>

        <main className="mx-auto max-w-7xl p-4 md:p-6">{children}</main>

        <nav className="fixed inset-x-0 bottom-0 z-30 grid border-t border-slate-200 bg-white md:hidden" style={{ gridTemplateColumns: `repeat(${nav.length}, 1fr)` }}>
          {nav.map((n) => (
            <Link key={n.href} href={n.href}
              className={`flex flex-col items-center py-2 text-[10px] ${pathname === n.href ? "text-brand-700" : "text-slate-500"}`}>
              <span className="text-base">{n.icon}</span>{n.label}
            </Link>
          ))}
        </nav>
      </div>
    </AppCtx.Provider>
  );
}
