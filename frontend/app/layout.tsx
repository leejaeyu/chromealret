import "./globals.css";
import MobileNav from "../components/MobileNav";
import { Inter, DM_Mono } from "next/font/google";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });
const mono = DM_Mono({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-dm-mono", display: "swap" });

export const metadata = {
  title: "Chrome Hearts / SHOP Monitor",
  description: "실시간 SHOP 메뉴 감시 대시보드"
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  userScalable: false,
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="ko" className={`${inter.variable} ${mono.variable}`}><body><MobileNav />{children}</body></html>;
}
