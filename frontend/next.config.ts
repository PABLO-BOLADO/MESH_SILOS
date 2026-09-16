import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Static export so the one-click installer can bundle the whole
  // UI into a single Python binary without needing Node.js at
  // runtime. The launcher mounts the resulting ``out/`` directory
  // via FastAPI's StaticFiles.
  output: "export",
  images: { unoptimized: true },
  trailingSlash: true,
};

export default nextConfig;