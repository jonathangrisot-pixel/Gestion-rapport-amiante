import Image from "next/image";
import Link from "next/link";
import { OcrDriver } from "@/components/OcrDriver";
import { PipelineDriver } from "@/components/PipelineDriver";

export function AppHeader({ email }: { email: string | undefined }) {
  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-[1600px] items-center justify-between px-6 py-3">
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2 font-semibold text-brand-700">
            <Image src="/logo.png" alt="" width={32} height={32} />
            Reprise historique amiante
          </Link>
          <nav className="flex gap-4 text-sm text-slate-600">
            <Link href="/" className="hover:text-slate-900">
              Bâtiments
            </Link>
            <Link href="/modeles" className="hover:text-slate-900">
              Modèles d&apos;export
            </Link>
          </nav>
        </div>
        <div className="flex items-center gap-3 text-sm text-slate-500">
          <PipelineDriver />
          <OcrDriver />
          <span>{email}</span>
          <form action="/auth/signout" method="post">
            <button className="btn-ghost" type="submit">
              Déconnexion
            </button>
          </form>
        </div>
      </div>
    </header>
  );
}
