import Image from "next/image";
import { LoginForm } from "./LoginForm";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ erreur?: string }>;
}) {
  const { erreur } = await searchParams;
  const initialError = erreur === "non-autorise" ? "Ce compte n'est pas autorisé sur cette application." : null;
  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div className="card w-full max-w-sm">
        <Image src="/logo.png" alt="Diagamter — Amiante, diagnostic et contrôle" width={128} height={128} priority className="mx-auto mb-4" />
        <h1 className="mb-1 text-lg font-semibold">Reprise historique amiante</h1>
        <p className="mb-6 text-sm text-slate-500">Accès réservé. Connectez-vous avec votre compte.</p>
        <LoginForm initialError={initialError} />
      </div>
    </main>
  );
}
