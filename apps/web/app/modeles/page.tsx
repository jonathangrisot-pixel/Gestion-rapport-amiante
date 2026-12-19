import { AppHeader } from "@/components/AppHeader";
import { TemplatesManager } from "@/components/TemplatesManager";
import { requireUser } from "@/lib/auth";

export const dynamic = "force-dynamic";

export default async function TemplatesPage() {
  const { user } = await requireUser();
  return (
    <>
      <AppHeader email={user.email} />
      <main className="mx-auto max-w-[1600px] p-6">
        <h1 className="mb-4 text-xl font-semibold">Modèles d&apos;export</h1>
        <TemplatesManager userId={user.id} />
      </main>
    </>
  );
}
