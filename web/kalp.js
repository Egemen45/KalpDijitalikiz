/* 3B kalp. Pozu yalnızca oynatma saatinin (bas) fonksiyonudur. Kullanıcının onayladığı görünüm ve hareket.
   Karıncık kasılması EKG'de bulunan vuruya bağlıdır; kulakçığın 0,16 sn önceliği temsilîdir, ölçülmez. */
import * as THREE from "three";
import { GLTFLoader } from "/static/vendor/GLTFLoader.js";

const KULAKCIK_ONCE_S = 0.16;     // kulakçık kasılması vurudan bu kadar önce başlar
const GECIS_S = 0.05;             // erken vuru önceki hareketi keserse yumuşatma
const kulakcik = [], karincik = [];
const q1 = new THREE.Quaternion(), q2 = new THREE.Quaternion();
let cizer, sahne, kamera, govde, boy, hazir = null, gozlemci = null, kap = null;

const ornekle = (iz, v, t) => iz.ara.evaluate(v ? Math.max(0, Math.min(1, t / v.sure)) : 0);
function pozla(izler, bas, fs, vurular, once, uygun) {
  let son = null, onceki = null;
  for (let i = vurular.length - 1; i >= 0; i--) {
    const v = vurular[i];
    if (!uygun(v) || v.s - once * fs > bas) continue;
    if (!son) son = v; else { onceki = v; break; }
  }
  const t = (v) => (bas - v.s) / fs + once, ts = son ? t(son) : 0;
  const w = son && onceki && ts < GECIS_S && t(onceki) < onceki.sure + GECIS_S ? ts / GECIS_S : 1;
  for (const iz of izler) {
    const hedef = iz.kemik[iz.ozellik];
    if (w < 1) {
      const a = Array.from(ornekle(iz, onceki, t(onceki))), b = ornekle(iz, son, ts);
      if (iz.ozellik === "quaternion") hedef.copy(q1.fromArray(a).slerp(q2.fromArray(b), w));
      else hedef.set(a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w, a[2] + (b[2] - a[2]) * w);
    } else hedef.fromArray(ornekle(iz, son, ts));
  }
  return son;
}
async function yukle() {
  cizer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  cizer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
  cizer.toneMapping = THREE.ACESFilmicToneMapping; cizer.toneMappingExposure = 1.15;
  sahne = new THREE.Scene(); kamera = new THREE.PerspectiveCamera(28, 1, 0.1, 200);
  sahne.add(new THREE.HemisphereLight(0xffffff, 0xc9b8b4, 1.7));
  const ana = new THREE.DirectionalLight(0xfff6ee, 2.4); ana.position.set(5, 9, 12); sahne.add(ana);
  const arka = new THREE.DirectionalLight(0xdde9f5, 1.1); arka.position.set(-9, 4, -6); sahne.add(arka);
  govde = new THREE.Group(); sahne.add(govde);
  const g = await new GLTFLoader().loadAsync("/static/vendor/kalp-web.glb?v=23");
  g.scene.traverse((o) => { if (o.isMesh) { o.frustumCulled = false; if (o.material.map) o.material.map.anisotropy = 8; } });
  for (const iz of g.animations[0].tracks) {
    const n = iz.name.lastIndexOf("."), ad = iz.name.slice(0, n), kemik = g.scene.getObjectByName(ad);
    if (kemik) (/atrium/.test(ad) ? kulakcik : karincik).push({ kemik, ozellik: iz.name.slice(n + 1), ara: iz.createInterpolant() });
  }
  const kutu = new THREE.Box3().setFromObject(g.scene);
  boy = kutu.getSize(new THREE.Vector3()); g.scene.position.sub(kutu.getCenter(new THREE.Vector3())); govde.add(g.scene);
}
function boyutla() {
  const w = kap.clientWidth, h = kap.clientHeight; if (!w || !h) return;
  cizer.setSize(w, h, false); kamera.aspect = w / h;
  const f = Math.tan(THREE.MathUtils.degToRad(kamera.fov / 2));
  kamera.position.set(0, 0, 1.1 * Math.max(boy.y / (2 * f), boy.x / (2 * f * kamera.aspect)) + boy.z / 2);
  kamera.updateProjectionMatrix();
}
/** Kalbi verilen kaba yerleştirir. Çizer bir kez kurulur; sayfa değişince yalnızca tuval taşınır. */
export async function kalpKur(yeniKap) {
  await (hazir ??= yukle());
  kap = yeniKap; kap.replaceChildren(cizer.domElement);
  gozlemci?.disconnect(); gozlemci = new ResizeObserver(boyutla); gozlemci.observe(kap); boyutla();
  let tut = null;
  kap.onpointerdown = (e) => { tut = [e.clientX, e.clientY, govde.rotation.y, govde.rotation.x]; kap.setPointerCapture(e.pointerId); };
  kap.onpointermove = (e) => { if (!tut) return; govde.rotation.y = tut[2] + (e.clientX - tut[0]) * 0.008; govde.rotation.x = Math.max(-0.7, Math.min(0.7, tut[3] + (e.clientY - tut[1]) * 0.006)); };
  kap.onpointerup = kap.onpointercancel = () => { tut = null; };
  kap.ondblclick = () => govde.rotation.set(0, 0, 0);
  /** Döner: o anda geçerli karıncık vurusu. Erken karıncık vurusundan önce kulakçık kasılmaz. */
  return (bas, fs, vurular) => {
    pozla(kulakcik, bas, fs, vurular, KULAKCIK_ONCE_S, (v) => v.l !== "V");
    const v = pozla(karincik, bas, fs, vurular, 0, () => true);
    cizer.render(sahne, kamera);
    return v;
  };
}
