import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { ThemeProvider } from "@/components/theme-provider";
import { Toaster } from "@/components/ui/sonner";
import { Sidebar } from "@/components/sidebar";
import { DataSourceProvider } from "@/components/data-source-provider";
import { MotionConfig } from "framer-motion";

/**
 * Two families, and only two: Inter for prose/UI, JetBrains Mono for every
 * identifier, score, hash and timestamp. SILOS is a tool for reading data, so
 * numbers are the primary content and they get a real typeface rather than
 * inherited `font-mono` platform defaults.
 */
const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const mono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-jb",
  display: "swap",
});

export const metadata: Metadata = {
  title: "SILOS — Local-first silo mapping",
  description:
    "Consolidate reporting across silos without moving data. Designed for RGPD · LOPDGDD · EU AI Act · ENS-media.",
  applicationName: "SILOS",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${inter.variable} ${mono.variable} font-sans antialiased`}>
        <ThemeProvider attribute="class" defaultTheme="light" enableSystem>
          <DataSourceProvider>
            {/* Reduced-motion users opt out of every animation site-wide. */}
            <MotionConfig reducedMotion="user">
              <a href="#main" className="skip-link">
                Skip to main content
              </a>

              {/* Column on mobile so the sub-md nav bar sits above <main>;
                  row from md so the rail sits beside it. */}
              <div className="flex min-h-screen flex-col md:flex-row">
                <Sidebar />
                <main
                  id="main"
                  className="flex min-w-0 flex-1 flex-col focus:outline-none"
                >
                  {children}
                </main>
              </div>

              <Toaster richColors position="bottom-right" />
            </MotionConfig>
          </DataSourceProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}