"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

export default function RegisterPage() {
  const router = useRouter();
  const [form, setForm] = useState({ username: "", email: "", password: "", password_confirm: "" });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault(); setError(""); setLoading(true);
    try {
      const response = await fetch("/api/auth/register/", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(form) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "가입 신청에 실패했습니다.");
      router.replace("/pending");
    } catch (err) { setError(err instanceof Error ? err.message : "가입 신청에 실패했습니다."); }
    finally { setLoading(false); }
  }
  return <main className="auth-shell"><section className="auth-art"><div className="cross-mark">✦</div><p className="eyebrow">CHROME HEARTS / MEMBERSHIP</p><h1>감시실에<br /><em>합류</em>하세요.</h1><p className="muted">가입 신청 후 관리자가 승인하면 모니터링과 Telegram 알림을 사용할 수 있습니다.</p></section><section className="auth-card"><div className="brand-line"><span className="brand-symbol">CH</span><span>REQUEST ACCESS</span></div><h2>회원가입 신청</h2><p className="muted">관리자 승인 전에는 대시보드에 들어갈 수 없습니다.</p><form onSubmit={submit}><label>아이디<input required minLength={3} value={form.username} onChange={e => setForm({ ...form, username: e.target.value })} /></label><label>이메일<input type="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} /></label><label>비밀번호<input type="password" required minLength={8} value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} /></label><label>비밀번호 확인<input type="password" required minLength={8} value={form.password_confirm} onChange={e => setForm({ ...form, password_confirm: e.target.value })} /></label>{error && <p className="form-error">{error}</p>}<button className="primary full" disabled={loading}>{loading ? "신청 중…" : "가입 신청"}<span>↗</span></button></form><p className="auth-link"><a href="/login">이미 계정이 있나요? 로그인 →</a></p></section></main>;
}
