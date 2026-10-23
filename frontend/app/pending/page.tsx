import Link from "next/link";

export default function PendingPage() {
  return <main className="page-center pending-page"><div className="pending-card"><span className="brand-symbol">CH</span><p className="eyebrow">ACCESS REVIEW</p><h1>승인 대기 중입니다.</h1><p className="muted">관리자가 가입 신청을 확인하면 로그인할 수 있습니다. 승인이 완료된 뒤 다시 로그인해주세요.</p><Link className="primary" href="/login">로그인 화면으로 <span>↗</span></Link></div></main>;
}
