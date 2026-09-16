import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { ThemeProvider } from "@/components/theme-provider";
import { Toaster } from "@/components/ui/sonner";
import { Sidebar } from "@/components/sidebar";
import { MotionConfig } from "framer-motion";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });

export const metadata: Metadata = {
  title: "SILOS — Local-first silo mapping",
  description: "Consolidate reporting across silos without moving data. Designed for RGPD · LOPDGDD · EU AI Act · ENS-media.",
  applicationName: "SILOS",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${inter.variable} font-sans antialiased`}>
        <ThemeProvider
          attribute="class"
          defaultTheme="light"
          enableSystem
        >
          {/* Reduced-motion users opt out of every animation site-wide. */}
          <MotionConfig reducedMotion="user">
            <div className="flex min-h-screen bg-background">
              <Sidebar />
              <main className="flex-1 min-w-0 flex flex-col">
                {children}
              </main>
            </div>
            <Toaster richColors position="bottom-right" />
          </MotionConfig>
        </ThemeProvider>
      </body>
    </html>
  );
}