import "server-only";

import type { SupabaseClient } from "@supabase/supabase-js";

/** Liste récursivement tous les objets sous un préfixe d'un bucket. */
export async function listAllObjects(
  client: SupabaseClient,
  bucket: string,
  prefix: string,
): Promise<string[]> {
  const result: string[] = [];
  const pageSize = 1000;
  let offset = 0;
  for (;;) {
    const { data, error } = await client.storage
      .from(bucket)
      .list(prefix, { limit: pageSize, offset, sortBy: { column: "name", order: "asc" } });
    if (error) throw new Error(`Listing ${bucket}/${prefix} : ${error.message}`);
    if (!data || data.length === 0) break;
    for (const entry of data) {
      const full = prefix ? `${prefix}/${entry.name}` : entry.name;
      // Un "dossier" Storage n'a pas d'id ni de métadonnées
      if (entry.id === null || entry.id === undefined) {
        result.push(...(await listAllObjects(client, bucket, full)));
      } else {
        result.push(full);
      }
    }
    if (data.length < pageSize) break;
    offset += pageSize;
  }
  return result;
}

/** Supprime une liste d'objets par paquets. Retourne le nombre d'objets supprimés. */
export async function removeObjects(client: SupabaseClient, bucket: string, paths: string[]): Promise<number> {
  const unique = Array.from(new Set(paths.filter(Boolean)));
  let removed = 0;
  for (let i = 0; i < unique.length; i += 500) {
    const chunk = unique.slice(i, i + 500);
    const { data, error } = await client.storage.from(bucket).remove(chunk);
    if (error) throw new Error(`Suppression ${bucket} : ${error.message}`);
    removed += data?.length ?? 0;
  }
  return removed;
}

/** Supprime tout ce qui se trouve sous <prefix>/ dans chaque bucket. */
export async function purgePrefix(
  client: SupabaseClient,
  buckets: readonly string[],
  prefix: string,
  knownPaths: { bucket: string; path: string }[] = [],
): Promise<Record<string, number>> {
  const summary: Record<string, number> = {};
  for (const bucket of buckets) {
    const listed = await listAllObjects(client, bucket, prefix);
    const known = knownPaths.filter((k) => k.bucket === bucket).map((k) => k.path);
    summary[bucket] = await removeObjects(client, bucket, [...listed, ...known]);
    const remaining = await listAllObjects(client, bucket, prefix);
    if (remaining.length > 0) {
      throw new Error(`${remaining.length} objet(s) restant(s) dans ${bucket}/${prefix} après suppression`);
    }
  }
  return summary;
}
