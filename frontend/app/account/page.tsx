"use client";

import { FormEvent, useEffect, useState } from "react";

type AccountState = {
  username: string;
  email: string;
  approval_status: string;
  chrome_hearts?: { connected: boolean; status: string; email: string } | null;
};

export default function AccountPage() {
  const [user, setUser] = useState<AccountState | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [cookies, setCookies] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    const response = await fetch("/api/account/", { credentials: "include" });
    if (response.ok) setUser(await response.json());
  }

  useEffect(() => { void load(); }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const parsedCookies = cookies.trim() ? JSON.parse(cookies) : {};
      const response = await fetch("/api/chrome-hearts/account/", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password, cookies: parsedCookies }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "계정 저장에 실패했습니다.");
      setMessage(data.connected ? "계정과 로그인 세션이 연결되었습니다." : "계정은 저장했지만 세션 쿠키가 없어 장바구니 사용 전 로그인이 필요합니다.");
      setPassword("");
      await load();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "입력값을 확인해주세요.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="dashboard-shell">
      <aside className="sidebar">
        <div className="sidebar-brand"><span className="brand-symbol">CH</span><div><b>Chrome Hearts</b><small>SHOP MONITOR</small></div></div>
        <nav><a href="/dashboard">◎ Overview</a><a href="/settings/telegram">◌ Telegram</a><a href="/notifications">⌁ Notifications</a><a className="active" href="/account">⚙ Account</a></nav>
      </aside>
      <section className="dashboard-main">
        <header className="topbar"><div><p className="eyebrow">ACCOUNT</p><h1>내 계정</h1></div></header>
        <section className="account-layout">
          {user ? <>
            <article className="panel account-profile">
              <p className="eyebrow">PROFILE</p>
              <div className="profile-heading"><div className="profile-mark">{user.username.slice(0, 1).toUpperCase()}</div><div><h2>{user.username}</h2><p>{user.email || "이메일 미등록"}</p></div></div>
              <div className="account-status"><span className="status-dot ok" />{user.approval_status === "APPROVED" ? "사용 중인 계정" : user.approval_status}</div>
              <div className="profile-rule" />
              <p className="eyebrow">CHROME HEARTS ACCOUNT</p>
              <p className="muted">연결된 Chrome Hearts 계정으로 Telegram 장바구니 작업을 실행합니다.</p>
              {user.chrome_hearts ? <div className={`linked-account ${user.chrome_hearts.connected ? "is-connected" : ""}`}><span className="linked-account-dot" /><div><b>{user.chrome_hearts.email}</b><small>{user.chrome_hearts.connected ? "로그인 세션 연결됨" : "세션 재연결 필요"}</small></div></div> : <div className="linked-account empty"><span className="linked-account-dot" /><div><b>아직 연결된 계정이 없습니다.</b><small>오른쪽 입력란에서 계정을 연결하세요.</small></div></div>}
            </article>
            <article className="panel account-credentials">
              <div className="credentials-heading"><div><p className="eyebrow">CHROME HEARTS LOGIN</p><h2>스토어 계정 연결</h2></div><span className="secure-badge">PRIVATE</span></div>
              <p className="muted credentials-intro">Chrome Hearts 로그인 정보를 저장하면 새 상품을 확인했을 때 선택한 사이즈를 장바구니에 담을 수 있습니다.</p>
              <form className="account-form" onSubmit={save}>
                <label className="account-field"><span>이메일</span><input type="email" required value={email} onChange={e => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="username" /></label>
                <label className="account-field"><span>비밀번호</span><input type="password" required value={password} onChange={e => setPassword(e.target.value)} placeholder="Chrome Hearts 비밀번호" autoComplete="current-password" /></label>
                <div className="session-field"><div className="session-field-heading"><span>로그인 세션 쿠키 <em>선택</em></span><small>이미 로그인된 세션이 있다면 JSON으로 붙여넣으세요.</small></div><textarea value={cookies} onChange={e => setCookies(e.target.value)} placeholder='{"sid":"..."}' spellCheck={false} /></div>
                <div className="security-callout"><span className="security-icon">✓</span><p>비밀번호는 암호화되어 저장되며 Telegram 메시지나 화면에 표시되지 않습니다.</p></div>
                {message && <p className={`account-message ${message.includes("실패") || message.includes("확인") ? "is-error" : ""}`}>{message}</p>}
                <button className="primary account-submit" disabled={busy}>{busy ? "연결 확인 중…" : "계정 연결 저장"}<span>→</span></button>
              </form>
            </article>
          </> : <div className="panel account-loading"><span className="spinner" /></div>}
        </section>
      </section>
    </main>
  );
}
