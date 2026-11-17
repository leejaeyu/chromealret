"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

export default function MobileNav() {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  async function logout() {
    await fetch("/api/auth/logout/", { method: "POST", credentials: "include" });
    setOpen(false);
    router.replace("/login");
  }
  return <>
    <button className="global-mobile-menu" aria-label={open ? "메뉴 닫기" : "메뉴 열기"} aria-expanded={open} onClick={() => setOpen(!open)}><span /><span /><span /></button>
    {open && <button className="mobile-nav-scrim" aria-label="메뉴 닫기" onClick={() => setOpen(false)} />}
    <aside className={`global-mobile-drawer ${open ? "open" : ""}`}>
      <div className="sidebar-brand"><span className="brand-symbol">CH</span><div><b>Chrome Hearts</b><small>SHOP MONITOR</small></div></div>
      <nav><a href="/dashboard">◎ Overview</a><a href="/stock">⌁ Stock History</a><a href="/notifications">⌁ Notifications</a><a href="/settings/telegram">◌ Telegram</a><a href="/account">⚙ Account</a><button className="mobile-logout" onClick={logout}>↪ 로그아웃</button></nav>
    </aside>
  </>;
}
