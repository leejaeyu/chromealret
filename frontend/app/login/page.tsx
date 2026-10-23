"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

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
      router.replace("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "로그인에 실패했습니다.");
    } finally { setLoading(false); }
  }

  return <main className="auth-shell">
    <section className="auth-art">
      <div className="cross-mark">✦</div>
      <p className="eyebrow">CHROME HEARTS / CONTROL ROOM</p>
      <h1>SHOP의 변화를<br /><em>먼저</em> 발견하세요.</h1>
      <p className="muted">공식 사이트의 메뉴 구조를 조용히 감시하고, 새로운 카테고리가 생기면 바로 알려드립니다.</p>
      <div className="auth-stats"><span><b>24/7</b><small>monitoring</small></span><span><b>SQLite</b><small>history</small></span><span><b>Telegram</b><small>alerts</small></span></div>
    </section>
    <section className="auth-card">
      <div className="brand-line"><span className="brand-symbol">CH</span><span>PRIVATE ACCESS</span></div>
      <h2>Control room 로그인</h2>
      <p className="muted">허용된 운영자만 감시 설정을 변경할 수 있습니다.</p>
      <form onSubmit={submit}>
        <label>아이디<input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username" inputMode="text" required /></label>
        <label>비밀번호<input value={password} onChange={e => setPassword(e.target.value)} type="password" autoComplete="current-password" inputMode="text" required /></label>
        {error && <p className="form-error">{error}</p>}
        <button className="primary full" disabled={loading}>{loading ? "확인 중…" : "로그인"}<span>↗</span></button>
      </form>
      <p className="legal">로컬 또는 인증된 네트워크에서만 사용하세요.</p>
      <p className="auth-link"><a href="/register">회원가입 신청 →</a></p>
    </section>
  </main>;
}
