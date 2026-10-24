"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

type Status = { configured: boolean; status: string; bot_username?: string; bot_name?: string; chat_id?: string; last_error?: string };
type Code = { deep_link: string; command: string; expires_in_seconds: number };

async function api(path: string, options?: RequestInit) {
  const response = await fetch(`/api${path}`, { credentials: "include", ...options });
  const data = await response.json();
  if (response.status === 401) throw new Error("AUTH_REQUIRED");
  if (!response.ok) throw new Error(data.detail || "요청에 실패했습니다.");
  return data;
}

const steps = ["연결 시작", "Bot Token", "Start 인증", "연결 완료"];

export default function TelegramSettingsPage() {
  const router = useRouter();
  const [status, setStatus] = useState<Status | null>(null);
  const [token, setToken] = useState("");
  const [code, setCode] = useState<Code | null>(null);
  const [step, setStep] = useState(0);
  const [guideStep, setGuideStep] = useState(1);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api("/telegram/status/");
      setStatus(data);
      if (data.status === "CONNECTED") setStep(3);
      else if (data.status === "WAITING_FOR_START" || data.status === "TOKEN_VERIFIED") setStep(2);
    } catch (e) {
      if (e instanceof Error && e.message === "AUTH_REQUIRED") router.replace("/login");
      else setError(e instanceof Error ? e.message : "상태를 불러오지 못했습니다.");
    }
  }, [router]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(""), 2400);
    return () => window.clearTimeout(timer);
  }, [message]);

  async function action(path: string, body?: object, nextStep?: number) {
    setBusy(true); setError(""); setMessage("");
    try {
      const data = await api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
      if (data.deep_link) setCode(data);
      if (nextStep !== undefined) setStep(nextStep);
      setMessage(data.message || "완료되었습니다.");
      await load();
    } catch (e) { setError(e instanceof Error ? e.message : "요청에 실패했습니다."); }
    finally { setBusy(false); }
  }

  if (!status) return <main className="page-center"><span className="spinner" /> Telegram 설정 불러오는 중…</main>;
  const connected = status.status === "CONNECTED";

  return <main className="dashboard-shell">
    <aside className="sidebar"><div className="sidebar-brand"><span className="brand-symbol">CH</span><div><b>Chrome Hearts</b><small>SHOP MONITOR</small></div></div><nav><a href="/dashboard">◎ Overview</a><a className="active" href="/settings/telegram"><img className="telegram-nav-icon" src="/telegram-logo.svg" alt="" />Telegram</a><a href="/notifications">⌁ Notifications</a><a href="/account">⚙ Account</a></nav></aside>
    <section className="dashboard-main">
      <header className="topbar"><div><p className="eyebrow">ACCOUNT / TELEGRAM</p><h1><img className="telegram-title-icon" src="/telegram-logo.svg" alt="" />Telegram 연결</h1></div><a className="ghost" href="/dashboard">대시보드로 돌아가기</a></header>
      {message && <div className="toast">{message}</div>}
      {connected ? <section className="connected-hero panel"><div className="connected-orbit"><img src="/telegram-logo.svg" alt="Telegram" /><span>✓</span></div><p className="eyebrow">CONNECTION ACTIVE</p><h2>Telegram이 연결되어 있습니다.</h2><p className="muted">이 계정은 이미 Chrome Hearts 알림을 받고 있습니다. 다시 연결할 필요가 없습니다.</p><div className="connected-meta"><b>{status.bot_username ? `@${status.bot_username}` : status.bot_name || "환경설정 Bot"}</b><span>개인 채팅 연결됨</span></div><div className="button-row"><button className="secondary" disabled={busy} onClick={() => action("/telegram/test/")}>테스트 메시지</button><button className="secondary" disabled={busy} onClick={() => action("/telegram/disconnect/", undefined, 0)}>연결 해제</button></div></section> : <>
        <div className="wizard-progress">{steps.map((label, index) => <div className={`progress-step ${index <= step ? "active" : ""}`} key={label}><span>{index + 1}</span><small>{label}</small></div>)}</div>
        {step === 0 && <section className="wizard-intro panel"><div className="wizard-intro-copy"><div className="wizard-spark"><i /><i /><i /></div><div><p className="eyebrow">STEP 01 / CONNECTION START</p><h2>알림 연결을 시작할까요?</h2><p className="muted">몇 단계만 지나면 Chrome Hearts 변경 알림을 개인 Telegram으로 받을 수 있습니다.</p></div></div><div className="wizard-intro-actions"><button className="primary start-button" onClick={() => { setStep(1); setGuideStep(1); setCode(null); setMessage(""); setError(""); }}>연결 시작 <span>→</span></button></div></section>}
        {step === 1 && guideStep < 5 && <section className="telegram-guide panel"><div className="guide-heading"><div><p className="eyebrow">STEP 02 / TELEGRAM GUIDE</p><h2><img className="telegram-section-icon" src="/telegram-logo.svg" alt="" />Telegram Bot 만들기</h2><p className="muted">이미지를 따라 BotFather에서 Bot을 만들고 토큰을 준비하세요.</p></div><span className="guide-heading-actions">{guideStep === 1 && <a className="secondary guide-open" href="https://t.me/BotFather" target="_blank" rel="noreferrer"><img src="/telegram-logo.svg" alt="" />Telegram 열기 ↗</a>}<span className="count-badge">{guideStep} / 4</span></span></div><img className="guide-image" src={`/step2_${guideStep}.png`} alt={`Telegram 연결 안내 ${guideStep}단계`} loading={guideStep === 1 ? "eager" : "lazy"} />{guideStep === 4 && <div className="inline-token"><p className="eyebrow">TOKEN INPUT</p><p className="muted token-hint">BotFather에서 발급된 토큰을 복사해서 입력하세요.</p><input className="wide-input" type="password" value={token} onChange={e => setToken(e.target.value)} placeholder="Bot Token 입력" /><div className="inline-token-actions"><button className="secondary" onClick={() => setGuideStep(3)}>이전</button><button className="primary" disabled={busy || !token.trim()} onClick={() => action("/telegram/verify-token/", { token }, 2)}>{busy ? "확인 중…" : "Token 확인하고 다음 단계"}<span>→</span></button></div></div>}<div className="guide-controls">{guideStep === 1 && <button className="secondary" onClick={() => setStep(0)}>이전 단계</button>}{guideStep > 1 && guideStep < 4 && <button className="secondary" onClick={() => setGuideStep(guideStep - 1)}>이전</button>}{guideStep < 4 && <button className="primary" onClick={() => setGuideStep(guideStep + 1)}>다음 단계 <span>→</span></button>}</div></section>}
        {step === 1 && false && <section className="wizard-card panel wizard-entrance"><div className="step-number">03</div><div className="step-copy"><p className="eyebrow">STEP 03 / TOKEN VERIFY</p><h2>Bot Token을 입력하세요.</h2><p className="muted">BotFather에서 발급한 토큰을 입력하면 다음 단계로 이동합니다.</p><input className="wide-input" type="password" value={token} onChange={e => setToken(e.target.value)} placeholder="123456:AA..." autoFocus /><div className="wizard-actions"><button className="secondary" onClick={() => setGuideStep(4)}>이전 단계</button><button className="primary" disabled={busy || !token.trim()} onClick={() => action("/telegram/verify-token/", { token }, 2)}>{busy ? "확인 중…" : "Token 확인하고 다음 단계"} <span>→</span></button></div></div></section>}
        {step === 2 && <section className="wizard-card panel wizard-entrance"><div className="step-number">03</div><div className="step-copy"><p className="eyebrow">STEP 03_1 / PRIVATE START</p><h2><img className="telegram-section-icon" src="/telegram-logo.svg" alt="" />Bot 채팅에서 Start를 누르세요.</h2><p className="muted">인증 링크를 열고 Start 버튼을 누른 뒤, 다시 이 화면으로 돌아와 확인 버튼을 눌러주세요.</p>{status.bot_username && <p className="connection-note">Token 확인 완료 · <b>@{status.bot_username}</b></p>}<button className="secondary" disabled={busy || !status.configured} onClick={() => action("/telegram/issue-code/")}>인증 링크 발급</button>{code && <div className="code-box"><a href={code.deep_link} target="_blank" rel="noreferrer"><img className="telegram-link-icon" src="/telegram-logo.svg" alt="" />Telegram 인증 링크 열기 ↗</a><small>인증 링크는 10분 동안 유효합니다.</small><p className="connection-note">Telegram에서 Start 버튼을 누른 뒤 아래 연결 확인 버튼을 눌러주세요.</p></div>}<div className="wizard-actions"><button className="secondary" onClick={() => { setStep(1); setGuideStep(4); }}>이전 단계</button><button className="primary" disabled={busy || !code} onClick={() => action("/telegram/check-connection/", undefined, 3)}>Telegram에서 Start 버튼을 누른 뒤 연결 확인 <span>→</span></button></div></div></section>}
        {error && <p className="form-error wizard-error">{error}</p>}
      </>}
    </section>
  </main>;
}
