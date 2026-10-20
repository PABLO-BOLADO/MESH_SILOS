import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { ThemeProvider } from "@/components/theme-provider";
import { Toaster } from "@/components/ui/sonner";
import { DataSourceProvider } from "@/components/data-source-provider";
import { SessionGuard } from "@/components/session-guard";
import { I18nProvider } from "@/lib/i18n";
import { MotionConfig } from "framer-motion";

/**
 * Two families, and only two: Inter for prose/UI, JetBrains Mono for every
 * identifier, score, hash and timestamp. MESH_SILOS is a tool for reading data, so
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
  title: "MESH_SILOS — Local-first silo mapping",
  description:
    "Consolidate reporting across silos without moving data. Designed for RGPD · LOPDGDD · EU AI Act · ENS-media.",
  applicationName: "MESH_SILOS",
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
          {/* The language is a client decision: the static HTML is built in
              English and cannot know the reader's choice. The provider sets
              the real language after mount. */}
          <I18nProvider>
            <DataSourceProvider>
              {/* Reduced-motion users opt out of every animation site-wide. */}
              <MotionConfig reducedMotion="user">
                {/* Renders the rail + main for signed-in routes only, and lets
                    /login through bare. See components/session-guard.tsx for why
                    the check has to be client-side. */}
                <SessionGuard>{children}</SessionGuard>

                <Toaster richColors position="bottom-right" />
              </MotionConfig>
            </DataSourceProvider>
          </I18nProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}