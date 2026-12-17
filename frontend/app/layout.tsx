import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = { title: "Document Intelligence", description: "Invoice and document processing" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="top">
          <Link href="/" className="brand">Document Intelligence</Link>
          <nav>
            <Link href="/">Documents</Link>
            <Link href="/search">Search</Link>
          </nav>
        </header>
        <main>{children}</main>
      </body>
    </html>
  );
}
