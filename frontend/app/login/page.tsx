"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { safeNextPath } from "../../lib/authRedirect";

export default function LoginPage() {
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(""); setLoading(true);
    try {
      const response = await fetch("/api/auth/login/", {
        method: "POST", headers: { "Content-Type": "application/json" },
        credentials: "include", body: JSON.stringify({ username, password })
      });
      const data = await response.json();
      if (!response.ok) {
        if (data.approval_status === "PENDING") { router.replace("/pending"); return; }
        throw new Error(data.detail || "로그인에 실패했습니다.");
      }
      const requestedPath = new URLSearchParams(window.location.search).get("next");
      router.replace(safeNextPath(requestedPath));
    } catch (err) {
      setError(err instanceof Error ? err.message : "로그인에 실패했습니다.");
    } finally { setLoading(false); }
  }

  return <main className="auth-shell">
    <section className="auth-art">
      <div className="cross-mark">✦</div>
      <p className="eyebrow">CHROME HEARTS / REAL-TIME SHOP MONITOR</p>
      <h1>Chrome Hearts<br /><em>실시간 SHOP 감시</em></h1>
      <p className="muted">공식 온라인 스토어의 메뉴와 상품 변화를 주기적으로 확인하고, 새로운 변화가 감지되면 Telegram으로 알려드립니다.</p>
      <div className="auth-stats"><span><b>실시간</b><small>shop monitoring</small></span><span><b>변경 감지</b><small>history</small></span><span><b>Telegram</b><small>alerts</small></span></div>
    </section>
    <section className="auth-card">
      <div className="brand-line"><span className="brand-symbol">CH</span><span>CHROME HEARTS SHOP MONITOR</span></div>
      <h2>로그인</h2>
      <p className="muted">Chrome Hearts 실시간 SHOP 감시를 시작하세요.</p>
      <form onSubmit={submit}>
        <label>이메일<input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username" inputMode="email" type="email" required /></label>
        <label>비밀번호<input value={password} onChange={e => setPassword(e.target.value)} type="password" autoComplete="current-password" inputMode="text" required /></label>
        {error && <p className="form-error">{error}</p>}
        <button className="primary full" disabled={loading}>{loading ? "확인 중…" : "로그인"}<span>↗</span></button>
      </form>
      <p className="legal">로컬 또는 인증된 네트워크에서만 사용하세요.</p>
      <p className="auth-link"><a href="/register">회원가입 신청 →</a></p>
    </section>
  </main>;
}
