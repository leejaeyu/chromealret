"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";

type Menu = { name: string; url?: string | null; parent?: string | null; depth: number; position: number };
type EventRow = { id: number; event_type: string; menu_identity: string; detected_at: string; notification_status: string; new_data_json?: string };
type State = { status: Record<string, unknown>; monitoring?: { nodes?: Record<string, Record<string, number>>; elements?: Record<string, Record<string, number>>; disappeared?: number; reappeared?: number; new_product_paths?: number }; menus: Menu[]; events: EventRow[] };
type TelegramStatus = { status: string; bot_username?: string; bot_name?: string };

async function api(path: string, options?: RequestInit) {
  const response = await fetch(`/api${path}`, { credentials: "include", ...options });
  if (response.status === 401) throw new Error("AUTH_REQUIRED");
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "요청에 실패했습니다.");
  return data;
}

function formatDate(value: unknown) {
  if (!value) return "—";
  return new Date(String(value)).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" });
}

export default function DashboardPage() {
  const router = useRouter();
  const [state, setState] = useState<State | null>(null);
  const [busy, setBusy] = useState("");
  const [user, setUser] = useState<{ username: string; email?: string } | null>(null);
  const [telegram, setTelegram] = useState<TelegramStatus | null>(null);
  const [message, setMessage] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);

  const load = useCallback(async () => {
    try { const [next, account, telegramStatus] = await Promise.all([api("/state/"), api("/account/"), api("/telegram/status/")]); setState(next); setUser(account); setTelegram(telegramStatus); }
    catch (error) { if (error instanceof Error && error.message === "AUTH_REQUIRED") router.replace("/login"); else setMessage("상태를 불러오지 못했습니다."); }
  }, [router]);
  useEffect(() => { load(); const timer = setInterval(load, 15000); return () => clearInterval(timer); }, [load]);

  async function action(label: string, path: string, options?: RequestInit) {
    setBusy(label); setMessage("");
    try { await api(path, options); setMessage(`${label} 완료`); await load(); }
    catch (error) { if (error instanceof Error && error.message === "AUTH_REQUIRED") router.replace("/login"); else setMessage(error instanceof Error ? error.message : "실패했습니다."); }
    finally { setBusy(""); }
  }

  const topMenus = useMemo(() => state?.menus.filter(menu => menu.depth === 0) || [], [state]);
  const childrenOf = (parent: string) => state?.menus.filter(menu => menu.parent === parent) || [];
  const status = state?.status || {};
  const monitoring = state?.monitoring || {};
  const elementCount = (kind: string) => Object.values(monitoring.elements?.[kind] || {}).reduce((sum, value) => sum + value, 0);

  if (!state) return <main className="page-center"><span className="spinner" /> 대시보드 연결 중…</main>;
  return <main className="dashboard-shell">
    <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
      <div className="sidebar-brand"><span className="brand-symbol">CH</span><div><b>Chrome Hearts</b><small>SHOP MONITOR</small></div></div>
      <nav><a className="active" href="/dashboard">◎ Overview</a><a href="/stock">⌁ Stock History</a><a href="/notifications">⌁ Notifications</a><a href="/settings/telegram"><img className="telegram-nav-icon" src="/telegram-logo.svg" alt="" />Telegram</a><a href="/account">⚙ Account</a></nav>
      <div className="sidebar-bottom"><span className="live-dot" /> monitor service online<br /><small>local control room</small></div>
    </aside>
    <section className="dashboard-main">
      <header className="topbar"><div className="topbar-title"><button className="mobile-menu" aria-label={menuOpen ? "메뉴 닫기" : "메뉴 열기"} aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}><span /><span /><span /></button><div><p className="eyebrow">SATURDAY / CONTROL ROOM</p><h1>SHOP overview</h1></div></div><div className="top-actions"><span className="status-pill"><i /> MONITORING</span><span className="user-chip">{user?.username || "사용자"}</span><button className="ghost" onClick={() => action("로그아웃", "/auth/logout/", { method: "POST" })}>로그아웃</button></div></header>
      {message && <div className="toast">{message}</div>}
      <section className="metrics"><article><span className="metric-label">현재 메뉴</span><strong>{String(status.menu_count ?? state.menus.length)}</strong><small>registered SHOP nodes</small></article><article><span className="metric-label">상품 / 버튼</span><strong>{elementCount("PRODUCT")} <em>/</em> {elementCount("BUTTON")}</strong><small>page graph elements</small></article><article><span className="metric-label">재등장</span><strong>{String(monitoring.reappeared ?? 0)}</strong><small>appearance episodes</small></article><article><span className="metric-label">마지막 성공</span><strong className="date-value">{formatDate(status.last_success_at)}</strong><small>{status.last_error ? String(status.last_error) : "next: " + formatDate(status.next_check_at)}</small></article></section>
      <section className="panel telegram-summary"><div className="telegram-summary-heading"><img className="telegram-summary-icon" src="/telegram-logo.svg" alt="Telegram" /><div><p className="eyebrow">TELEGRAM ALERTS</p><h2>{telegram?.status === "CONNECTED" ? "Telegram 연결됨" : "Telegram 미연결"}</h2><p className="muted">{telegram?.status === "CONNECTED" ? `${telegram.bot_username ? `@${telegram.bot_username}` : "알림 Bot"}으로 변경 알림을 받습니다.` : "변경 알림을 받으려면 Telegram을 연결하세요."}</p></div></div>{telegram?.status === "CONNECTED" ? <div className="telegram-actions"><span className="status-pill"><i /> CONNECTED</span><button className="secondary" disabled={!!busy} onClick={() => action("Telegram 테스트", "/telegram-test/", { method: "POST" })}>테스트 메시지</button></div> : <a className="primary" href="/settings/telegram">Telegram 연결하기 <span>→</span></a>}</section>
      <div className="content-grid">
        <section className="panel menu-panel"><div className="panel-heading"><div><p className="eyebrow">LIVE STRUCTURE</p><h2>SHOP navigation</h2></div><span className="count-badge">{state.menus.length} nodes</span></div><div className="menu-tree">{topMenus.map(menu => <div className="tree-item" key={`${menu.name}-${menu.position}`}><div className="tree-row"><span className="tree-icon">{menu.depth ? "└" : "✦"}</span><b>{menu.name}</b>{menu.url && <a href={menu.url} target="_blank">↗</a>}</div>{childrenOf(menu.name).map(child => <div className="tree-child" key={`${child.name}-${child.position}`}><span>↳</span><span>{child.name}</span>{child.url && <a href={child.url} target="_blank">↗</a>}</div>)}</div>)}{!topMenus.length && <p className="muted">아직 정상 스냅샷이 없습니다.</p>}</div></section>
      </div>
      <section className="panel events-panel"><div className="panel-heading"><div><p className="eyebrow">AUDIT TRAIL</p><h2>최근 변경 이력</h2></div><span className="count-badge">last {state.events.length}</span></div><div className="event-list">{state.events.length ? state.events.slice(0, 8).map(event => <div className="event-row" key={event.id}><span className={`event-type ${event.event_type.toLowerCase()}`}>{event.event_type.replace("_", " ")}</span><b>{event.menu_identity.replace("url:https://www.chromehearts.com/", "")}</b><span className="event-time">{formatDate(event.detected_at)}</span><span className="event-status">{event.notification_status}</span></div>) : <p className="muted">아직 변경 이력이 없습니다.</p>}</div></section>
    </section>
  </main>;
}
