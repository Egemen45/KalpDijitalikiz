/* Sayfa: Giriş (FG-29/39). E-posta + parola; parola sunucuda bcrypt özetiyle karşılaştırılır,
   oturum HttpOnly çerezdeki JWT ile taşınır ve 30 dk işlemsizlikte kapanır (FOG-18).
   Google ile girişin iki yolu var (S.google): "kod" sunucuda yürür, hata olursa buraya ?google_hata=<kod> ile
   dönülür; "dugme" gizli anahtar istemez, Google'ın kendi düğmesi kimlik belirtecini verir, sunucu doğrular. */
"use strict";
const GOOGLE_HATA = {
  yapilandirilmamis: "Google ile giriş bu kurulumda ayarlanmamış.",
  iptal: "Google ile giriş iptal edildi.",
  akis: "Giriş isteğinin süresi doldu veya istek bu tarayıcıdan başlatılmadı. Yeniden deneyin.",
  ulasilamadi: "Google'a ulaşılamadı. İnternet bağlantınızı kontrol edip yeniden deneyin.",
  dogrulama: "Google'dan gelen kimlik bilgisi doğrulanamadı. Yeniden deneyin.",
  hesap_yok: "Bu Google hesabının e-postasıyla kayıtlı bir kullanıcı yok. Hesabı sistem yöneticisi açar.",
  pasif: "Bu kullanıcı hesabı kapatılmış. Sistem yöneticisine başvurun.",
  baska_kimlik: "Bu kullanıcı başka bir Google hesabına bağlı. Sistem yöneticisine başvurun.",
  eposta_guvenilmez: "Google bu e-posta adresinin size ait olduğunu kesinleştiremiyor. E-posta ve parolayla giriş yapın.",
  vt_yok: "Veri tabanı kapalı olduğu için giriş yapılamıyor.",
  vt_hata: "Giriş sırasında veri tabanı hatası oluştu. Yeniden deneyin.",
};
const googleHatasi = (kod) => { $("gSonuc").innerHTML = `<span class="flag">${esc(GOOGLE_HATA[kod] || "Google ile giriş tamamlanamadı.")}</span>`; };

/** Google'ın düğmesini çizer. Google bu adresi "localhost" olarak tanır; 127.0.0.1'de önce oraya geçilir. */
async function googleDugmesi() {
  const kutu = $("gDugme");
  if (location.hostname === "127.0.0.1") {
    kutu.innerHTML = `<a class="google" href="${location.protocol}//localhost:${location.port}/#/giris">Google ile devam et</a>`;
    return;
  }
  try {
    if (!window.google?.accounts?.id) await new Promise((tamam, hata) => {
      const s = document.createElement("script");
      s.src = "https://accounts.google.com/gsi/client"; s.onload = tamam; s.onerror = hata;
      document.head.append(s);
    });
    const r = await fetch("/api/auth/google/nonce");
    const j = await r.json();
    if (!r.ok) { googleHatasi(j.kod); return; }
    google.accounts.id.initialize({ client_id: j.client_id, nonce: j.nonce, callback: googleTamamla });
    google.accounts.id.renderButton(kutu, { type: "standard", theme: "outline", size: "large", text: "continue_with", locale: "tr" });
  } catch (e) { googleHatasi("ulasilamadi"); }
}

async function googleTamamla(yanit) {
  $("gSonuc").textContent = "Kontrol ediliyor";
  try {
    const r = await fetch("/api/auth/google/kimlik", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ credential: yanit.credential }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { googleHatasi(j.kod); await googleDugmesi(); return; }        // nonce tek kullanımlık: düğme yenilenir
    S.user = j.kullanici;
    await baslat();
    goto("ana");
  } catch (e) { $("gSonuc").innerHTML = `<span class="flag">Sunucuya ulaşılamadı. Programın açık olduğunu kontrol edin.</span>`; }
}

PAGES.giris = {
  html: () => `
<section class="giris">
  <h1>Giriş yapın</h1>
  <form id="girisForm" autocomplete="on">
    <label>E-posta<input id="gEposta" type="email" autocomplete="username" required></label>
    <label>Parola<input id="gParola" type="password" autocomplete="current-password" required></label>
    <button class="asil" type="submit">Giriş yap</button>
  </form>
  ${S.google === "dugme" ? `<p class="ayrac">veya</p><div id="gDugme"></div>` : ""}
  ${S.google === "kod" ? `<p class="ayrac">veya</p>
  <a class="google" href="/api/auth/google/basla"><svg viewBox="0 0 48 48" width="20" height="20" aria-hidden="true">
    <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>
    <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>
    <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>
    <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>
  </svg>Google ile devam et</a>` : ""}
  <p id="gSonuc" role="status"></p>
  <p class="tip">${S.google === "dugme" ? "Google ile ilk girişte bu bilgisayarda size bir hekim hesabı açılır." : "Hesabınız yoksa sistem yöneticisi oluşturur."} E-posta adresiniz yalnızca giriş için kullanılır, kimseyle paylaşılmaz.</p>
</section>`,

  ac() {
    const kod = new URLSearchParams(location.search).get("google_hata");
    if (kod) {
      googleHatasi(kod);
      history.replaceState(null, "", location.pathname + location.hash);      // yenilemede eski hata görünmesin
    }
    if (S.google === "dugme") googleDugmesi();
    $("girisForm").onsubmit = async (e) => {
      e.preventDefault();
      $("gSonuc").textContent = "Kontrol ediliyor";
      try {
        const r = await fetch("/api/auth/login", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ eposta: $("gEposta").value, parola: $("gParola").value }),
        });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) { $("gSonuc").innerHTML = `<span class="flag">${esc(j.error || "Giriş başarısız")}</span>`; return; }
        $("gParola").value = "";
        S.user = j.kullanici;
        await baslat();
        goto("ana");
      } catch (err) { $("gSonuc").innerHTML = `<span class="flag">Sunucuya ulaşılamadı. Programın açık olduğunu kontrol edin.</span>`; }
    };
  },
};
