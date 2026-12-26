import type { Metadata } from "next";
import { Bricolage_Grotesque, Martian_Mono, Onest } from "next/font/google";
import "@/globals.css";
import { AuthProvider } from "@/context/AuthContext";
import { PreferencesProvider } from "@/context/PreferencesContext";

const bricolage = Bricolage_Grotesque({
  subsets: ["latin"],
  weight: ["500", "600", "700", "800"],
  variable: "--font-heading",
  display: "swap",
});

const onest = Onest({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-body",
  display: "swap",
});

const martianMono = Martian_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "CampusOS · PSG Tech Student Portal",
  description: "CampusOS student portal for PSG College of Technology.",
  manifest: "/manifest.webmanifest",
  icons: {
    icon: "/icon.svg",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`h-full antialiased dark ${bricolage.variable} ${onest.variable} ${martianMono.variable}`}
      suppressHydrationWarning
    >
      <body className="min-h-full bg-[var(--ec-bg)] text-[var(--ec-text)] font-sans text-[16px] leading-relaxed selection:bg-[var(--ec-primary)]/30 selection:text-[var(--ec-text)]">
        <PreferencesProvider>
          <AuthProvider>{children}</AuthProvider>
        </PreferencesProvider>
      </body>
    </html>
  );
}
