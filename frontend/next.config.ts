import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Static export so the one-click installer can bundle the whole
  // UI into a single Python binary without needing Node.js at
  // runtime. The launcher mounts the resulting ``out/`` directory
  // via FastAPI's StaticFiles.
  output: "export",
  images: { unoptimized: true },
  trailingSlash: true,
  // A constant build id is what makes `mesh_silos/backend/csp_hashes.json` reproducible.
  // Next otherwise writes a fresh random id into the inline hydration
  // bootstrap on every build, so the inline bytes -- and therefore every
  // sha256 in the CSP allow-list -- changed on each `npm run build`. The
  // committed hash file could then never be checked against a rebuild, and
  // the tree went dirty after every local build.
  generateBuildId: () => "mesh-silos",
};

export default nextConfig;