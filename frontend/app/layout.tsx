import type { Metadata } from "next";
import { Saira } from "next/font/google";
import { SessionProvider } from "@/components/session";
import "./globals.css";

const saira = Saira({ subsets: ["latin"], variable: "--font-saira" });

export const metadata: Metadata = {
  title: { default: "ReplayOps", template: "%s | ReplayOps" },
  description: "Replay a production incident step by step, and test what would have prevented it.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={saira.variable}>
      <body>
        <SessionProvider>{children}</SessionProvider>
      </body>
    </html>
  );
}
