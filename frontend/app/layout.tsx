import "./globals.css";

export const metadata = {
  title: "Chrome Hearts / SHOP Monitor",
  description: "실시간 SHOP 메뉴 감시 대시보드"
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="ko"><body>{children}</body></html>;
}
