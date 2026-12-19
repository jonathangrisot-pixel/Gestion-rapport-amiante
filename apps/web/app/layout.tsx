import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Reprise historique amiante",
  description: "Reprise d'historique DTA / RAT / RAD : import PDF multi-passes, traçabilité, doublons, croquis et export.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="fr">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
