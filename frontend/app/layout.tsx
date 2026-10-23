import "./globals.css";
import MobileNav from "../components/MobileNav";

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
  return <html lang="ko"><body><MobileNav />{children}</body></html>;
}
