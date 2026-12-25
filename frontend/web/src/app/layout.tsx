import type { Metadata } from "next";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "@fontsource/newsreader/400.css";
import "@fontsource/newsreader/400-italic.css";
import "@fontsource/newsreader/500.css";
import "@fontsource/newsreader/600.css";
import "./globals.css";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { SentryInit } from "@/components/SentryInit";

export const metadata: Metadata = {
  title: "Synesthesia — AI Music Analysis Studio",
  description: "Hear any song. Play any song. Studio-grade AI chord extraction, stem mixing, and interactive playing guides.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className="h-full antialiased dark"
      style={
        {
          "--font-inter": '"Inter", system-ui, sans-serif',
          "--font-newsreader": '"Newsreader", "Georgia", serif',
        } as React.CSSProperties
      }
    >
      <body className="min-h-full flex flex-col bg-background text-on-surface">
        <SentryInit />
        <ErrorBoundary>{children}</ErrorBoundary>
      </body>
    </html>
  );
}
