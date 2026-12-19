"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

export interface TabCounts {
  documents: number;
  materials: number;
  duplicates: number;
  anomalies: number;
  sketches: number;
}

export function BuildingTabs({ buildingId, counts }: { buildingId: string; counts: TabCounts }) {
  const pathname = usePathname();
  const base = `/batiments/${buildingId}`;
  const tabs = [
    { href: base, label: "Documents & traitements", count: counts.documents },
    { href: `${base}/materiaux`, label: "Matériaux", count: counts.materials },
    { href: `${base}/doublons`, label: "Doublons à trancher", count: counts.duplicates, alert: counts.duplicates > 0 },
    { href: `${base}/anomalies`, label: "Journal d'anomalies", count: counts.anomalies, alert: counts.anomalies > 0 },
    { href: `${base}/croquis`, label: "Croquis & pièces", count: counts.sketches },
    { href: `${base}/export`, label: "Export" },
  ];
  return (
    <nav className="flex flex-wrap gap-1 border-b border-slate-200">
      {tabs.map((t) => {
        const active = pathname === t.href;
        return (
          <Link
            key={t.href}
            href={t.href}
            className={`-mb-px rounded-t-md border px-3 py-2 text-sm ${
              active
                ? "border-slate-200 border-b-white bg-white font-medium text-slate-900"
                : "border-transparent text-slate-600 hover:text-slate-900"
            }`}
          >
            {t.label}
            {typeof t.count === "number" && (
              <span
                className={`ml-1.5 rounded-full px-1.5 text-xs ${
                  t.alert ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-600"
                }`}
              >
                {t.count}
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );
}
