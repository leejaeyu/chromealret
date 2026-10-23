"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";

type Menu = { name: string; url?: string | null; parent?: string | null; depth: number; position: number };
type EventRow = { id: number; event_type: string; menu_identity: string; detected_at: string; notification_status: string; new_data_json?: string };
type State = { status: Record<string, unknown>; monitoring?: { nodes?: Record<string, Record<string, number>>; elements?: Record<string, Record<string, number>>; disappeared?: number; reappeared?: number; new_product_paths?: number }; menus: Menu[]; events: EventRow[] };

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
  const [message, setMessage] = useState("");
  const [interval, setCheckInterval] = useState("180");
  const [categoryInterval, setCategoryInterval] = useState("900");
  const [detailInterval, setDetailInterval] = useState("3600");

  const load = useCallback(async () => {
    try { const next = await api("/state/"); setState(next); if (next.status?.interval_seconds) setCheckInterval(String(next.status.interval_seconds)); if (next.status?.category_interval_seconds) setCategoryInterval(String(next.status.category_interval_seconds)); if (next.status?.detail_interval_seconds) setDetailInterval(String(next.status.detail_interval_seconds)); }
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
  const paused = Boolean(status.paused);

  if (!state) return <main className="page-center"><span className="spinner" /> 대시보드 연결 중…</main>;
  return <main className="dashboard-shell">
    <aside className="sidebar">
      <div className="sidebar-brand"><span className="brand-symbol">CH</span><div><b>Chrome Hearts</b><small>SHOP MONITOR</small></div></div>
      <nav><a className="active" href="/dashboard">◎ Overview</a><a href="/notifications">⌁ Notifications</a><a href="/settings/telegram">◌ Telegram</a><a href="/account">⚙ Account</a></nav>
      <div className="sidebar-bottom"><span className="live-dot" /> monitor service online<br /><small>local control room</small></div>
    </aside>
    <section className="dashboard-main">
      <header className="topbar"><div><p className="eyebrow">SATURDAY / CONTROL ROOM</p><h1>SHOP overview</h1></div><div className="top-actions"><span className={`status-pill ${paused ? "paused" : ""}`}><i /> {paused ? "PAUSED" : "MONITORING"}</span><button className="ghost" onClick={() => action("로그아웃", "/auth/logout/", { method: "POST" })}>로그아웃</button></div></header>
      {message && <div className="toast">{message}</div>}
      <section className="metrics"><article><span className="metric-label">현재 메뉴</span><strong>{String(status.menu_count ?? state.menus.length)}</strong><small>registered SHOP nodes</small></article><article><span className="metric-label">상품 / 버튼</span><strong>{elementCount("PRODUCT")} <em>/</em> {elementCount("BUTTON")}</strong><small>page graph elements</small></article><article><span className="metric-label">재등장</span><strong>{String(monitoring.reappeared ?? 0)}</strong><small>appearance episodes</small></article><article><span className="metric-label">마지막 성공</span><strong className="date-value">{formatDate(status.last_success_at)}</strong><small>{status.last_error ? String(status.last_error) : "next: " + formatDate(status.next_check_at)}</small></article></section>
      <div className="interval-box"><label>SHOP (초)<input type="number" min="30" max="86400" value={interval} onChange={e => setCheckInterval(e.target.value)} /></label><label>카테고리 (초)<input type="number" min="30" max="86400" value={categoryInterval} onChange={e => setCategoryInterval(e.target.value)} /></label><label>상품 상세 (초)<input type="number" min="30" max="86400" value={detailInterval} onChange={e => setDetailInterval(e.target.value)} /></label><button className="secondary" onClick={async () => { await action("간격 저장", "/interval/", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ seconds: Number(interval) }) }); await action("페이지 간격 저장", "/page-intervals/", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ category_seconds: Number(categoryInterval), detail_seconds: Number(detailInterval) }) }); }}>간격 저장</button></div>
      <div className="content-grid">
        <section className="panel menu-panel"><div className="panel-heading"><div><p className="eyebrow">LIVE STRUCTURE</p><h2>SHOP navigation</h2></div><span className="count-badge">{state.menus.length} nodes</span></div><div className="menu-tree">{topMenus.map(menu => <div className="tree-item" key={`${menu.name}-${menu.position}`}><div className="tree-row"><span className="tree-icon">{menu.depth ? "└" : "✦"}</span><b>{menu.name}</b>{menu.url && <a href={menu.url} target="_blank">↗</a>}</div>{childrenOf(menu.name).map(child => <div className="tree-child" key={`${child.name}-${child.position}`}><span>↳</span><span>{child.name}</span>{child.url && <a href={child.url} target="_blank">↗</a>}</div>)}</div>)}{!topMenus.length && <p className="muted">아직 정상 스냅샷이 없습니다.</p>}</div></section>
        <section className="panel operations"><div className="panel-heading"><div><p className="eyebrow">OPERATIONS</p><h2>Quick controls</h2></div></div><button className="primary full" disabled={!!busy} onClick={() => action("수동 확인", "/check/", { method: "POST" })}>{busy === "수동 확인" ? "확인 중…" : "지금 한 번 확인"}<span>↗</span></button><div className="button-row"><button className="secondary" onClick={() => action(paused ? "모니터 재개" : "모니터 일시정지", paused ? "/resume/" : "/pause/", { method: "POST" })}>{paused ? "재개" : "일시정지"}</button><button className="secondary" onClick={() => action("Telegram 테스트", "/telegram-test/", { method: "POST" })}>Telegram 테스트</button></div><div className="divider" /><p className="eyebrow">TEST LAB</p><div className="test-grid">{[["new_top", "신규 최상위"], ["new_submenu", "신규 하위"], ["new_product", "신규 상품"], ["new_button", "신규 버튼"], ["new_internal_link", "신규 내부 링크"], ["product_reappear", "상품 재등장"], ["button_reappear", "버튼 재등장"], ["renamed", "이름 변경"], ["reordered", "순서 변경"], ["repeat", "10회 반복"], ["http_500", "HTTP 500"]].map(([id, label]) => <button className="test-button" key={id} onClick={() => action(label, `/simulate/${id}/`, { method: "POST" })}>{label}</button>)}</div><button className="link-button" onClick={() => action("전체 자동 테스트", "/simulate-all/", { method: "POST" })}>전체 시나리오 실행 →</button></section>
      </div>
      <section className="panel events-panel"><div className="panel-heading"><div><p className="eyebrow">AUDIT TRAIL</p><h2>최근 변경 이력</h2></div><span className="count-badge">last {state.events.length}</span></div><div className="event-list">{state.events.length ? state.events.slice(0, 8).map(event => <div className="event-row" key={event.id}><span className={`event-type ${event.event_type.toLowerCase()}`}>{event.event_type.replace("_", " ")}</span><b>{event.menu_identity.replace("url:https://www.chromehearts.com/", "")}</b><span className="event-time">{formatDate(event.detected_at)}</span><span className="event-status">{event.notification_status}</span></div>) : <p className="muted">아직 변경 이력이 없습니다.</p>}</div></section>
    </section>
  </main>;
}
