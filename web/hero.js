// Landing hero: a slowly turning ring of real lecture slides in chalk-dust-filled space.
// Exposes window.lecternHero.start(container) / .stop(). Falls back silently if WebGL is missing.
import * as THREE from "/assets/vendor/three.min.js";

const BOARD = 0x1d3029;
const SLIDES = Array.from({ length: 8 }, (_, i) => `/assets/sample/${i + 1}.jpg`);

let running = null;

function dustSprite() {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.35, "rgba(255,255,255,.55)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function roundedMask() {
  // rounded-corner alpha mask for the slide planes
  const c = document.createElement("canvas");
  c.width = 512; c.height = 288;
  const g = c.getContext("2d");
  g.fillStyle = "#000"; g.fillRect(0, 0, 512, 288);
  g.fillStyle = "#fff";
  g.beginPath(); g.roundRect(2, 2, 508, 284, 16); g.fill();
  return new THREE.CanvasTexture(c);
}

const easeOut = t => 1 - Math.pow(1 - t, 3);

function start(container) {
  stop();
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "high-performance" });
  } catch {
    container.classList.add("no-webgl");
    return;
  }
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.fog = new THREE.Fog(BOARD, 9, 20);
  const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
  camera.position.set(0, 0.9, 12.5);

  // ---- ring of slides
  const ring = new THREE.Group();
  const loader = new THREE.TextureLoader();
  const mask = roundedMask();
  const planeGeo = new THREE.PlaneGeometry(3.2, 1.8);
  const edgeGeo = new THREE.PlaneGeometry(3.25, 1.85);
  const R = 4.3, N = SLIDES.length;
  const slides = SLIDES.map((src, i) => {
    const tex = loader.load(src, () => { if (reduce) renderer.render(scene, camera); });
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 8;
    const mat = new THREE.MeshBasicMaterial({ map: tex, alphaMap: mask, transparent: true, side: THREE.FrontSide, fog: true });
    const mesh = new THREE.Mesh(planeGeo, mat);
    const a = (i / N) * Math.PI * 2;
    mesh.userData = { a, y: Math.sin(i * 1.7) * 0.35 };
    // thin chalk-coloured border so slides read against the board
    const edge = new THREE.Mesh(edgeGeo, new THREE.MeshBasicMaterial({ color: 0x6f8f82, alphaMap: mask, transparent: true, fog: true }));
    edge.position.z = -0.012;
    mesh.add(edge);
    mesh.userData.edge = edge;
    ring.add(mesh);
    return mesh;
  });
  ring.rotation.x = -0.08;
  scene.add(ring);

  // ---- chalk dust
  const COUNT = innerWidth < 700 ? 1400 : 3200;
  const pos = new Float32Array(COUNT * 3), seed = new Float32Array(COUNT * 3), home = new Float32Array(COUNT * 3);
  for (let i = 0; i < COUNT; i++) {
    home[i * 3] = (Math.random() - 0.5) * 30;
    home[i * 3 + 1] = (Math.random() - 0.5) * 16;
    home[i * 3 + 2] = (Math.random() - 0.5) * 18 - 2;
    seed[i * 3] = Math.random() * 100;
    seed[i * 3 + 1] = 0.15 + Math.random() * 0.35;
    seed[i * 3 + 2] = Math.random();
    // start in a tight burst at the ring's centre, then drift out to "home"
    pos[i * 3] = (Math.random() - 0.5) * 0.6;
    pos[i * 3 + 1] = (Math.random() - 0.5) * 0.6;
    pos[i * 3 + 2] = (Math.random() - 0.5) * 0.6;
  }
  const dustGeo = new THREE.BufferGeometry();
  dustGeo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  const dust = new THREE.Points(dustGeo, new THREE.PointsMaterial({
    size: 0.1, map: dustSprite(), color: 0xf3efe2, transparent: true, opacity: 0.75,
    depthWrite: false, blending: THREE.AdditiveBlending, sizeAttenuation: true, fog: true,
  }));
  scene.add(dust);

  // ---- layout: ring sits right of the headline on wide screens, centred below on narrow ones
  function resize() {
    const w = container.clientWidth, h = container.clientHeight;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    const wide = w > 980;
    ring.position.set(wide ? 3.0 : 0, wide ? -0.1 : -1.7, wide ? -1.4 : -4.5);
    dust.position.x = wide ? 1.5 : 0;
  }
  const ro = new ResizeObserver(resize);
  ro.observe(container);
  resize();

  // ---- pointer parallax
  const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
  const onMove = e => {
    const r = container.getBoundingClientRect();
    pointer.tx = ((e.clientX - r.left) / r.width - 0.5) * 2;
    pointer.ty = ((e.clientY - r.top) / r.height - 0.5) * 2;
  };
  addEventListener("pointermove", onMove);

  // ---- pause when hidden / scrolled away
  let visible = true;
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; });
  io.observe(container);

  const t0 = performance.now();
  let raf = 0, spin = 0;
  const INTRO = 2.2;
  function frame() {
    raf = requestAnimationFrame(frame);
    if (!visible || document.hidden) return;
    const t = (performance.now() - t0) / 1000;
    const intro = reduce ? 1 : Math.min(1, t / INTRO);
    const e = easeOut(intro);

    pointer.x += (pointer.tx - pointer.x) * 0.05;
    pointer.y += (pointer.ty - pointer.y) * 0.05;

    if (!reduce) spin += 0.0016;
    ring.rotation.y = spin + pointer.x * 0.25 + (1 - e) * -1.4;
    ring.rotation.x = -0.08 + pointer.y * 0.06;

    slides.forEach((m, i) => {
      // each slide flies out from the centre to its place on the ring, staggered
      const k = reduce ? 1 : easeOut(Math.min(1, Math.max(0, (t - i * 0.09) / 1.5)));
      const r = R * k;
      const a = m.userData.a;
      m.position.set(Math.sin(a) * r, m.userData.y + Math.sin(t * 0.6 + i) * 0.08, Math.cos(a) * r);
      m.rotation.y = a;
      m.scale.setScalar(0.3 + 0.7 * k);
      // the slide facing the camera is lit; slides turning away fall into shadow
      const facing = Math.max(0, Math.cos(a + ring.rotation.y));
      const light = 0.38 + 0.62 * Math.pow(facing, 2.2);
      m.material.color.setScalar(light);
      m.userData.edge.material.color.setHex(0x6f8f82).multiplyScalar(0.5 + 0.7 * Math.pow(facing, 3));
    });

    for (let i = 0; i < COUNT; i++) {
      const s = seed[i * 3], sp = seed[i * 3 + 1];
      const hx = home[i * 3] + Math.sin(t * 0.3 * sp + s) * 0.6;
      let hy = home[i * 3 + 1] + ((t * sp * 0.25 + s) % 16);
      hy = ((hy + 8) % 16) - 8;           // slow upward drift, wrapping
      const hz = home[i * 3 + 2] + Math.cos(t * 0.25 * sp + s) * 0.6;
      pos[i * 3] = hx * e + pos[i * 3] * (1 - e) * 0.98;
      pos[i * 3 + 1] = hy * e + pos[i * 3 + 1] * (1 - e) * 0.98;
      pos[i * 3 + 2] = hz * e + pos[i * 3 + 2] * (1 - e) * 0.98;
    }
    dustGeo.attributes.position.needsUpdate = true;
    dust.rotation.y = pointer.x * 0.08;
    dust.rotation.x = pointer.y * 0.04;

    camera.position.x = pointer.x * 0.35;
    camera.position.y = 0.9 - pointer.y * 0.25;
    camera.lookAt(0, 0, 0);
    renderer.render(scene, camera);
    if (reduce) cancelAnimationFrame(raf);   // one still frame is enough
  }
  frame();
  requestAnimationFrame(() => container.classList.add("ready"));

  running = () => {
    cancelAnimationFrame(raf);
    removeEventListener("pointermove", onMove);
    ro.disconnect(); io.disconnect();
    scene.traverse(o => { o.geometry?.dispose?.(); if (o.material) { o.material.map?.dispose?.(); o.material.dispose?.(); } });
    renderer.dispose();
    renderer.domElement.remove();
  };
}

function stop() {
  if (running) { running(); running = null; }
}

window.lecternHero = { start, stop };
window.dispatchEvent(new Event("lectern-hero-ready"));
