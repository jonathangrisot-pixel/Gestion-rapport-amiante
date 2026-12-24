"use client";

import { getOcrWorker, rotateCanvas } from "@/components/OcrDriver";

/** Sous cette taille (en pixels), une image du Word est un logo ou une icône, pas un bulletin. */
const MIN_BULLETIN_SIDE = 900;
const MAX_SIDE = 3500;
const ROTATION_RETRY_BELOW = 60;

/**
 * Lit (OCR, dans le navigateur) les grandes images d'un Word : ce sont les bulletins d'analyse scannés.
 * Rien n'est envoyé à un service tiers. Renvoie le texte lu par nom d'image (« image104.jpg »).
 */
export async function readDocxImages(file: File, onProgress: (done: number, total: number) => void): Promise<Record<string, string>> {
  const JSZip = (await import("jszip")).default;
  const zip = await JSZip.loadAsync(await file.arrayBuffer());
  const entries = Object.values(zip.files).filter((f) => !f.dir && /^word\/media\/[^/]+\.(jpe?g|png)$/i.test(f.name));
  const out: Record<string, string> = {};
  const worker = await getOcrWorker();
  let done = 0;
  onProgress(0, entries.length);
  for (const entry of entries) {
    const name = entry.name.split("/").pop() as string;
    try {
      const blob = await entry.async("blob");
      const bitmap = await createImageBitmap(blob);
      if (Math.max(bitmap.width, bitmap.height) >= MIN_BULLETIN_SIDE) {
        const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.fillStyle = "#fff";
          ctx.fillRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
          const first = await worker.recognize(canvas);
          let text = first.data.text ?? "";
          let confidence = first.data.confidence ?? 0;
          if (confidence < ROTATION_RETRY_BELOW) {
            // Bulletin scanné de travers (souvent tourné d'un quart de tour)
            for (const angle of [90, 270] as const) {
              const turned = rotateCanvas(canvas, angle);
              const retry = await worker.recognize(turned);
              turned.width = 0;
              turned.height = 0;
              if ((retry.data.confidence ?? 0) > confidence + 5) {
                confidence = retry.data.confidence ?? 0;
                text = retry.data.text ?? "";
              }
            }
          }
          out[name] = text.trim();
        }
        canvas.width = 0;
        canvas.height = 0;
      }
      bitmap.close();
    } catch {
      // image illisible (format non géré par le navigateur) : le bulletin sera signalé si besoin
    }
    done += 1;
    onProgress(done, entries.length);
  }
  return out;
}
