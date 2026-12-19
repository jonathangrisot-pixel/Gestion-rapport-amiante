import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // exceljs / docx / jszip s'exécutent côté serveur (routes d'export, runtime Node.js)
  serverExternalPackages: ["exceljs"],
  experimental: {
    serverActions: { bodySizeLimit: "4mb" },
  },
};

export default nextConfig;
