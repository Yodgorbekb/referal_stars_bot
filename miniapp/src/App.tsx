import { useEffect, useState } from 'react';

type Dashboard = {
  first_name: string | null;
  referral_code: string;
  referral_link: string | null;
  total_referrals: number;
  qualified_referrals: number;
  balance_uzs: number;
  reward_per_referral_uzs: number;
  withdrawal_threshold_uzs: number;
  stars_reward_amount: number;
};

const money = (value: number) => new Intl.NumberFormat('uz-UZ').format(value);

export default function App() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const initData = window.Telegram?.WebApp?.initData ?? '';
    if (!initData) {
      setError('Mini App Telegram ichidan ochilganda ishlaydi. Botdagi Mini App tugmasidan kiring.');
      return;
    }
    fetch('/api/dashboard', { headers: { 'X-Telegram-Init-Data': initData } })
      .then(async (response) => {
        if (!response.ok) throw new Error('Ma’lumotlarni olishda xatolik. Botda /start yuboring.');
        return response.json() as Promise<Dashboard>;
      })
      .then(setData)
      .catch((reason: Error) => setError(reason.message));
  }, []);

  async function copyReferral() {
    if (!data?.referral_link) return;
    try {
      await navigator.clipboard.writeText(data.referral_link);
      setCopied(true);
      window.Telegram?.WebApp?.showAlert?.('Referral havola nusxalandi!');
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError('Havolani nusxalab bo‘lmadi. Havolani botdagi /referral bo‘limidan oling.');
    }
  }

  function shareReferral() {
    if (!data?.referral_link) return;
    const url = 'https://t.me/share/url?url=' + encodeURIComponent(data.referral_link)
      + '&text=' + encodeURIComponent('Botga mening havolam orqali qo‘shiling!');
    window.Telegram?.WebApp?.openTelegramLink?.(url);
    if (!window.Telegram?.WebApp?.openTelegramLink) window.open(url, '_blank', 'noopener,noreferrer');
  }

  if (error && !data) {
    return <main className="page"><section className="panel"><div className="brand">MYBOT</div><h1>Assalomu alaykum!</h1><p className="muted">{error}</p></section></main>;
  }
  if (!data) return <main className="page"><section className="panel"><div className="loader" /><p className="muted">Kabinet yuklanmoqda...</p></section></main>;

  const progress = Math.min(100, (data.balance_uzs / data.withdrawal_threshold_uzs) * 100);
  return (
    <main className="page">
      <header className="topbar"><div className="brand">MYBOT<span>•</span></div><div className="avatar">{(data.first_name || 'U').slice(0, 1).toUpperCase()}</div></header>
      <section className="hero">
        <div className="eyebrow">SHAXSIY KABINET</div>
        <h1>Salom, {data.first_name || 'do‘stimiz'}!</h1>
        <p>Do‘stlaringizni taklif qiling, tasdiqlangan har bir taklif uchun mukofot yig‘ing.</p>
      </section>
      <section className="balance-card">
        <div className="card-label">JAMI BALANS</div>
        <div className="balance">{money(data.balance_uzs)} <small>so‘m</small></div>
        <div className="progress-meta"><span>Yechish chegarasi</span><b>{money(data.withdrawal_threshold_uzs)} so‘m</b></div>
        <div className="progress"><span style={{ width: progress + '%' }} /></div>
        <p className="hint">Har bir tasdiqlangan referral: {money(data.reward_per_referral_uzs)} so‘m</p>
      </section>
      <section className="stats">
        <article className="stat"><span>👥</span><b>{data.total_referrals}</b><small>Jami takliflar</small></article>
        <article className="stat"><span>✅</span><b>{data.qualified_referrals}</b><small>Tasdiqlangan</small></article>
      </section>
      <section className="panel">
        <div className="section-heading"><div><div className="eyebrow">SIZNING HAVOLANGIZ</div><h2>Do‘stlarni taklif qiling</h2></div><span className="gift">🎁</span></div>
        <p className="muted">Shaxsiy havolangizni yuboring. Do‘stingiz botga kirib, talab qilingan kanalga qo‘shilgach, referral tasdiqlanadi.</p>
        <div className="link-box">{data.referral_link || 'Bot username sozlanmagan'}</div>
        <div className="actions"><button className="secondary" onClick={copyReferral}>{copied ? 'Nusxalandi ✓' : 'Havolani nusxalash'}</button><button className="primary" onClick={shareReferral}>Ulashish ↗</button></div>
      </section>
      <section className="panel payout">
        <div className="eyebrow">MUKOFOTLAR</div><h2>Yechish variantlari</h2>
        <div className="payout-row"><span>💵</span><div><b>{money(data.withdrawal_threshold_uzs)} so‘m</b><small>To‘lov so‘rovi, tekshiruvdan so‘ng</small></div></div>
        <div className="payout-row"><span>⭐</span><div><b>{data.stars_reward_amount} Telegram Stars</b><small>Stars bo‘yicha so‘rov, admin tasdig‘i bilan</small></div></div>
        <p className="fineprint">Yechish so‘rovlari tekshiruvdan o‘tadi. To‘lov usuli va bajarilish muddati bot qoidalarida ko‘rsatiladi.</p>
      </section>
      <footer>MYBOT · Taklif qiling. Natijani kuzating.</footer>
    </main>
  );
}
