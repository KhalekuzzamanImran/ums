import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import type { Metadata, Viewport } from "next";
import Script from "next/script";
import type { ReactNode } from "react";
import { themeBootstrap } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Common UMS", template: "%s · Common UMS" },
  description: "Industrial utility management and operational intelligence",
};
export const viewport: Viewport = { themeColor: [{ color: "#0f172a" }] };

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en" suppressHydrationWarning className={`${GeistSans.variable} ${GeistMono.variable}`}>
    <body className="font-sans">
      {children}
      <Script id="theme-bootstrap" strategy="beforeInteractive">{themeBootstrap}</Script>
    </body>
  </html>;
}
