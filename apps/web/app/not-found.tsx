import Link from "next/link";

export default function NotFound() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-3 p-6">
      <h1 className="text-lg font-semibold">Page introuvable</h1>
      <Link className="btn-secondary" href="/">Retour aux bâtiments</Link>
    </main>
  );
}
