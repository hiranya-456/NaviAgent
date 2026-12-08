export default function Header({ online }) {
  const label = online === null ? 'Checking…' : online ? 'Backend online' : 'Backend offline';
  const cls = online === null ? 'checking' : online ? 'on' : 'off';
  return (
    <header className="header">
      <div className="brand"><span className="logo">◈</span> NaviAgent</div>
      <div className="status" title={label}>
        <span className={`dot ${cls}`} /> {label}
      </div>
    </header>
  );
}