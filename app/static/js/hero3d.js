/* Interactive 3D gold ring – hand-written WebGL (no libraries, no network). */
(function () {
  'use strict';
  const canvas = document.getElementById('hero-canvas');
  if (!canvas) return;
  const fallback = document.getElementById('stage-fallback');
  const hint = document.getElementById('stage-hint');
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

  function useFallback() {
    canvas.hidden = true; if (hint) hint.hidden = true;
    if (fallback) fallback.hidden = false;
  }
  const gl = canvas.getContext('webgl', { alpha: true, antialias: true, premultipliedAlpha: true, powerPreference: 'high-performance' });
  if (!gl) { useFallback(); return; }

  /* ---------- tiny matrix library (column-major) ---------- */
  const M = {
    ident: () => new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]),
    mul(a, b) { const o = new Float32Array(16);
      for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
        let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s; } return o; },
    persp(fov, asp, n, f) { const t = 1 / Math.tan(fov / 2), o = new Float32Array(16);
      o[0] = t / asp; o[5] = t; o[10] = (f + n) / (n - f); o[11] = -1; o[14] = 2 * f * n / (n - f); return o; },
    lookAt(e, c, u) {
      let zx = e[0]-c[0], zy = e[1]-c[1], zz = e[2]-c[2], l = Math.hypot(zx, zy, zz); zx/=l; zy/=l; zz/=l;
      let xx = u[1]*zz-u[2]*zy, xy = u[2]*zx-u[0]*zz, xz = u[0]*zy-u[1]*zx; l = Math.hypot(xx, xy, xz); xx/=l; xy/=l; xz/=l;
      const yx = zy*xz-zz*xy, yy = zz*xx-zx*xz, yz = zx*xy-zy*xx;
      return new Float32Array([xx,yx,zx,0, xy,yy,zy,0, xz,yz,zz,0, -(xx*e[0]+xy*e[1]+xz*e[2]), -(yx*e[0]+yy*e[1]+yz*e[2]), -(zx*e[0]+zy*e[1]+zz*e[2]), 1]); },
    rotX(a) { const c = Math.cos(a), s = Math.sin(a); return new Float32Array([1,0,0,0, 0,c,s,0, 0,-s,c,0, 0,0,0,1]); },
    rotY(a) { const c = Math.cos(a), s = Math.sin(a); return new Float32Array([c,0,-s,0, 0,1,0,0, s,0,c,0, 0,0,0,1]); },
    scale(k) { const o = M.ident(); o[0] = o[5] = o[10] = k; return o; },
    trans(x, y, z) { const o = M.ident(); o[12] = x; o[13] = y; o[14] = z; return o; },
  };

  /* ---------- geometry ---------- */
  const R = 1.0;                                   // ring radius (to band centre)
  function sp(x, n) { return Math.sign(x) * Math.pow(Math.abs(x), n); }

  function buildTorus(R, t, w, n, U, V) {          // superellipse cross-section torus
    const pos = [], idx = [];
    for (let i = 0; i <= U; i++) {
      const u = i / U * Math.PI * 2, cu = Math.cos(u), su = Math.sin(u);
      for (let j = 0; j <= V; j++) {
        const v = j / V * Math.PI * 2, cv = Math.cos(v), sv = Math.sin(v);
        const x = sp(cv, 2 / n), y = sp(sv, 2 / n);
        const rad = R + t * x, z = w * y;
        let nx = sp(x, n - 1) / t, ny = sp(y, n - 1) / w; const l = Math.hypot(nx, ny); nx /= l; ny /= l;
        pos.push(rad * cu, rad * su, z, nx * cu, nx * su, ny);
      }
    }
    for (let i = 0; i < U; i++) for (let j = 0; j < V; j++) {
      const a = i * (V + 1) + j, b = a + V + 1;
      idx.push(a, b, a + 1, b, b + 1, a + 1);
    }
    return { v: new Float32Array(pos), i: new Uint16Array(idx) };
  }
  const buildBand = () => buildTorus(R, 0.09, 0.17, 3.2, 128, 28);

  function buildLathe(profile, seg, smooth) {      // profile: [[r,y],...] bottom -> top
    const pos = [], idx = [];
    for (let p = 0; p < profile.length; p++) {
      const [r, y] = profile[p];
      const a = profile[Math.max(0, p - 1)], b = profile[Math.min(profile.length - 1, p + 1)];
      let dr = b[0] - a[0], dy = b[1] - a[1], l = Math.hypot(dr, dy) || 1;
      const nr = dy / l, ny = -dr / l;
      for (let s = 0; s <= seg; s++) {
        const ang = s / seg * Math.PI * 2, c = Math.cos(ang), sn = Math.sin(ang);
        pos.push(r * c, y, r * sn, nr * c, ny, nr * sn);
      }
    }
    for (let p = 0; p < profile.length - 1; p++) for (let s = 0; s < seg; s++) {
      const a = p * (seg + 1) + s, b = a + seg + 1;
      idx.push(a, b, a + 1, b, b + 1, a + 1);
    }
    return { v: new Float32Array(pos), i: new Uint16Array(idx) };
  }

  function buildGem() {                            // brilliant-style, flat shaded facets
    const N = 8, rings = [
      { r: 0.00, y: 0.27, o: 0 },                  // table centre
      { r: 0.27, y: 0.27, o: 0 },                  // table edge
      { r: 0.42, y: 0.17, o: Math.PI / N },        // star / crown mid
      { r: 0.52, y: 0.00, o: 0 },                  // girdle
      { r: 0.30, y: -0.26, o: Math.PI / N },       // pavilion mid
      { r: 0.00, y: -0.44, o: 0 },                 // culet
    ];
    const P = rings.map(g => Array.from({ length: N }, (_, k) => {
      const a = g.o + k / N * Math.PI * 2; return [g.r * Math.cos(a), g.y, g.r * Math.sin(a)]; }));
    const out = [];
    function tri(a, b, c) {
      const ux = b[0]-a[0], uy = b[1]-a[1], uz = b[2]-a[2], vx = c[0]-a[0], vy = c[1]-a[1], vz = c[2]-a[2];
      let nx = uy*vz-uz*vy, ny = uz*vx-ux*vz, nz = ux*vy-uy*vx; const l = Math.hypot(nx, ny, nz) || 1; nx/=l; ny/=l; nz/=l;
      const cx = (a[0]+b[0]+c[0])/3, cy = (a[1]+b[1]+c[1])/3 - 0.0, cz = (a[2]+b[2]+c[2])/3;
      if (nx*cx + ny*(cy) * 0.35 + nz*cz < 0 && !(Math.abs(nx) < 1e-4 && Math.abs(nz) < 1e-4)) { nx=-nx; ny=-ny; nz=-nz; }
      if (Math.abs(nx) < 1e-4 && Math.abs(nz) < 1e-4) { ny = cy > 0 ? 1 : -1; nx = 0; nz = 0; }
      [a, b, c].forEach(p => out.push(p[0], p[1], p[2], nx, ny, nz));
    }
    for (let k = 0; k < N; k++) { const k2 = (k + 1) % N; tri([0, 0.27, 0], P[1][k], P[1][k2]); }      // table
    for (let g = 1; g < rings.length - 1; g++) for (let k = 0; k < N; k++) {                             // crown + pavilion strips
      const k2 = (k + 1) % N, A = P[g], B = P[g + 1];
      tri(A[k], B[k], A[k2]); tri(A[k2], B[k], B[k2]);
    }
    return { v: new Float32Array(out), n: out.length / 6 };
  }

  /* ---------- shaders ---------- */
  const VS = `attribute vec3 aPos; attribute vec3 aNor; uniform mat4 uModel; uniform mat4 uVP;
  varying vec3 vW; varying vec3 vN;
  void main(){ vec4 w = uModel*vec4(aPos,1.0); vW = w.xyz; vN = (uModel*vec4(aNor,0.0)).xyz; gl_Position = uVP*w; }`;
  const FS = `precision highp float;
  uniform vec3 uEye; uniform float uTime; uniform float uMode; uniform vec3 uTint; varying vec3 vW; varying vec3 vN;
  vec3 env(vec3 d){
    float h = d.y*0.5+0.5;
    vec3 c = mix(vec3(0.045,0.028,0.018), vec3(0.62,0.45,0.30), smoothstep(0.0,1.0,h));
    c += vec3(0.95,0.72,0.45)*exp(-pow((d.y+0.04)*4.5,2.0))*0.55;
    c += vec3(1.0,0.95,0.86)*pow(max(dot(d,normalize(vec3(0.6,0.7,0.5))),0.0),18.0)*2.4;
    c += vec3(1.0,0.90,0.80)*pow(max(dot(d,normalize(vec3(-0.8,0.3,0.4))),0.0),34.0)*1.8;
    c += vec3(1.0)*pow(max(dot(d,normalize(vec3(0.1,0.95,-0.35))),0.0),50.0)*2.8;
    vec3 l4 = normalize(vec3(sin(uTime*0.7),0.25,cos(uTime*0.7)));
    c += vec3(1.0,0.86,0.62)*pow(max(dot(d,l4),0.0),40.0)*1.4;
    return c;
  }
  void main(){
    vec3 N = normalize(vN), V = normalize(uEye - vW);
    if (dot(N,V) < 0.0) N = -N;
    float ndv = clamp(dot(N,V),0.0,1.0);
    vec3 R = reflect(-V,N);
    vec3 col;
    if (uMode > 1.5) {
      float fp = pow(1.0-ndv,2.5);
      vec3 irid = 0.5+0.5*cos(6.2831*(vec3(0.0,0.33,0.67)+ndv*1.3+uTime*0.05));
      col = env(R)*0.75 + vec3(0.93,0.90,0.86)*(0.28+0.35*ndv) + irid*fp*0.55;
    } else if (uMode < 0.5) {
      vec3 gold = uTint;
      float fres = pow(1.0-ndv,3.0);
      col = env(R)*gold*1.15 + env(R)*fres*0.35 + gold*0.035;
    } else {
      float F = 0.08 + 0.92*pow(1.0-ndv,4.0);
      vec3 T1 = refract(-V,N,0.70), T2 = refract(-V,N,0.72), T3 = refract(-V,N,0.74);
      if (dot(T1,T1) < 0.01) T1 = R; if (dot(T2,T2) < 0.01) T2 = R; if (dot(T3,T3) < 0.01) T3 = R;
      vec3 inside = vec3(env(vec3(T1.x,-T1.y,T1.z)).r, env(vec3(T2.x,-T2.y,T2.z)).g, env(vec3(T3.x,-T3.y,T3.z)).b);
      col = env(R)*F*1.4 + inside*(1.0-F)*vec3(1.05,1.0,0.95)*1.25; col = pow(col, vec3(1.25))*1.35;
      col += vec3(1.0,0.97,0.9)*pow(max(dot(R,normalize(vec3(sin(uTime*1.3),0.6,cos(uTime*1.3)))),0.0),90.0)*5.0;
    }
    col = 1.0 - exp(-col*1.25);
    gl_FragColor = vec4(pow(col, vec3(1.0/2.1)), 1.0);
  }`;
  const SVS = `attribute float aSeed; uniform mat4 uVP; uniform float uTime; uniform float uScale; varying float vA;
  void main(){
    float a = aSeed*6.2831 + uTime*(0.08+0.12*fract(aSeed*5.1));
    float r = 1.35 + 1.1*fract(aSeed*7.3);
    vec3 p = vec3(cos(a)*r, (fract(aSeed*13.1)-0.5)*2.8, sin(a)*r*0.75);
    gl_Position = uVP*vec4(p,1.0);
    float tw = 0.5+0.5*sin(uTime*2.2+aSeed*60.0);
    vA = tw*tw;
    gl_PointSize = (5.0+11.0*fract(aSeed*3.7))*(0.35+tw)*uScale/gl_Position.w;
  }`;
  const SFS = `precision mediump float; varying float vA;
  void main(){
    vec2 c = gl_PointCoord*2.0-1.0;
    float cross = exp(-abs(c.x)*9.0)*exp(-abs(c.y)*1.6) + exp(-abs(c.y)*9.0)*exp(-abs(c.x)*1.6);
    float core = exp(-dot(c,c)*7.0);
    float a = (cross*0.9+core)*vA;
    gl_FragColor = vec4(vec3(1.0,0.88,0.58)*a, a);
  }`;

  function compile(type, src) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  function program(vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    return p;
  }

  let prog, sprog, band, setting, gem, sparks, pearl, hoop;
  function buf(target, data) { const b = gl.createBuffer(); gl.bindBuffer(target, b); gl.bufferData(target, data, gl.STATIC_DRAW); return b; }
  try {
    prog = program(VS, FS); sprog = program(SVS, SFS);
    const b = buildBand();
    band = { vb: buf(gl.ARRAY_BUFFER, b.v), ib: buf(gl.ELEMENT_ARRAY_BUFFER, b.i), n: b.i.length };
    const s = buildLathe([[0.16, R - 0.01], [0.20, R + 0.08], [0.33, R + 0.25], [0.44, R + 0.33]], 28, true);
    setting = { vb: buf(gl.ARRAY_BUFFER, s.v), ib: buf(gl.ELEMENT_ARRAY_BUFFER, s.i), n: s.i.length };
    const g = buildGem(); gem = { vb: buf(gl.ARRAY_BUFFER, g.v), n: g.n };
    const pr = []; for (let i = 0; i <= 20; i++) { const th = i / 20 * Math.PI; pr.push([Math.sin(th), -Math.cos(th)]); }
    const pm = buildLathe(pr, 26, true); pearl = { vb: buf(gl.ARRAY_BUFFER, pm.v), ib: buf(gl.ELEMENT_ARRAY_BUFFER, pm.i), n: pm.i.length };
    const hm = buildTorus(0.30, 0.03, 0.03, 2, 56, 12); hoop = { vb: buf(gl.ARRAY_BUFFER, hm.v), ib: buf(gl.ELEMENT_ARRAY_BUFFER, hm.i), n: hm.i.length };
    const seeds = new Float32Array(90); for (let i = 0; i < seeds.length; i++) seeds[i] = Math.random();
    sparks = { vb: buf(gl.ARRAY_BUFFER, seeds), n: seeds.length };
  } catch (err) { console.warn('3D hero disabled:', err); useFallback(); return; }

  const loc = {
    aPos: gl.getAttribLocation(prog, 'aPos'), aNor: gl.getAttribLocation(prog, 'aNor'),
    uModel: gl.getUniformLocation(prog, 'uModel'), uVP: gl.getUniformLocation(prog, 'uVP'),
    uEye: gl.getUniformLocation(prog, 'uEye'), uTime: gl.getUniformLocation(prog, 'uTime'), uMode: gl.getUniformLocation(prog, 'uMode'), uTint: gl.getUniformLocation(prog, 'uTint'),
    sSeed: gl.getAttribLocation(sprog, 'aSeed'), sVP: gl.getUniformLocation(sprog, 'uVP'),
    sTime: gl.getUniformLocation(sprog, 'uTime'), sScale: gl.getUniformLocation(sprog, 'uScale'),
  };

  /* ---------- state & interaction ---------- */
  const eye = [0, 0.35, 5.6];
  let rx = 0.28, ry = 0.75, vx = 0, vy = 0, drag = false, lastX = 0, lastY = 0, idleAt = 0;
  const METALS = { gold: [1.0, 0.76, 0.34], rose: [1.0, 0.60, 0.50], silver: [0.86, 0.89, 0.95] };
  let tint = METALS.gold.slice(), tintTarget = METALS.gold;
  document.querySelectorAll('[data-metal]').forEach(b => b.addEventListener('click', () => {
    tintTarget = METALS[b.dataset.metal] || METALS.gold;
    document.querySelectorAll('[data-metal]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    const lab = document.getElementById('metal-label'); if (lab) lab.textContent = b.dataset.label || '';
    schedule();
  }));
  const heroEl = document.getElementById('hero');
  let px = 0, py = 0, tpx = 0, tpy = 0, scrollP = 0;
  window.addEventListener('pointermove', e => { tpx = e.clientX / innerWidth - 0.5; tpy = e.clientY / innerHeight - 0.5; schedule(); }, { passive: true });
  window.addEventListener('scroll', () => schedule(), { passive: true });
  const ORBITERS = [
    { m: 'pearl', s: 0.17, a: 2.1, b: 0.9, sp: 0.35, ph: 0.0, y: 0.55 }, { m: 'pearl', s: 0.11, a: 2.5, b: 1.1, sp: -0.28, ph: 2.0, y: -0.45 },
    { m: 'pearl', s: 0.08, a: 1.9, b: 0.8, sp: 0.5, ph: 4.0, y: 1.15 }, { m: 'gem', s: 0.24, a: 2.3, b: 1.0, sp: 0.3, ph: 1.0, y: 0.95 },
    { m: 'gem', s: 0.15, a: 2.0, b: 0.9, sp: -0.4, ph: 3.5, y: -0.85 }, { m: 'hoop', s: 1.0, a: 2.4, b: 1.0, sp: -0.2, ph: 5.0, y: 0.1 },
    { m: 'hoop', s: 0.7, a: 1.8, b: 0.7, sp: 0.25, ph: 2.6, y: -0.2 },
  ];
  let visible = true, raf = 0, t0 = performance.now(), dpr = 1;

  canvas.addEventListener('pointerdown', e => { drag = true; lastX = e.clientX; lastY = e.clientY; canvas.setPointerCapture(e.pointerId); if (hint) hint.style.opacity = 0; });
  canvas.addEventListener('pointermove', e => {
    if (!drag) return;
    const dx = e.clientX - lastX, dy = e.clientY - lastY; lastX = e.clientX; lastY = e.clientY;
    vy = dx * 0.010; vx = dy * 0.006; ry += vy; rx = Math.max(-0.7, Math.min(0.9, rx + vx)); idleAt = performance.now(); schedule();
  });
  const end = () => { drag = false; idleAt = performance.now(); };
  canvas.addEventListener('pointerup', end); canvas.addEventListener('pointercancel', end);

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(1, Math.round(canvas.clientWidth * dpr)), h = Math.max(1, Math.round(canvas.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    gl.viewport(0, 0, w, h);
  }
  if ('ResizeObserver' in window) new ResizeObserver(() => { resize(); schedule(); }).observe(canvas); else window.addEventListener('resize', () => { resize(); schedule(); });

  function bindMesh(m, indexed) {
    gl.bindBuffer(gl.ARRAY_BUFFER, m.vb);
    gl.enableVertexAttribArray(loc.aPos); gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, 24, 0);
    gl.enableVertexAttribArray(loc.aNor); gl.vertexAttribPointer(loc.aNor, 3, gl.FLOAT, false, 24, 12);
    if (indexed) gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, m.ib);
  }

  let last = performance.now();
  function frame(now) {
    raf = 0;
    const dt = Math.min(0.05, (now - last) / 1000); last = now;
    const time = (now - t0) / 1000;
    if (!drag) {
      vy *= 0.94; vx *= 0.94; ry += vy; rx += vx;
      rx += (0.28 - rx) * 0.02;
      if (!reduce && now - idleAt > 1800) ry += dt * 0.45;
    }
    // scroll progress through the hero, pointer parallax, metal blend
    scrollP = heroEl ? Math.min(1, Math.max(0, window.scrollY / Math.max(1, heroEl.offsetHeight * 0.9))) : 0;
    px += (tpx - px) * 0.06; py += (tpy - py) * 0.06;
    for (let i = 0; i < 3; i++) tint[i] += (tintTarget[i] - tint[i]) * 0.08;
    eye[0] = px * 1.4; eye[1] = 0.35 - py * 0.9; eye[2] = 6.4 - scrollP * 1.8;
    resize();
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);

    const aspect = canvas.width / canvas.height;
    const vp = M.mul(M.persp(0.56, aspect, 0.1, 50), M.lookAt(eye, [0, 0.05, 0], [0, 1, 0]));
    const model = M.mul(M.trans(0, scrollP * 0.35, 0), M.mul(M.rotX(rx + scrollP * 0.5), M.mul(M.rotY(ry + scrollP * 3.2), M.trans(0, -0.30, 0))));

    gl.useProgram(prog);
    gl.uniformMatrix4fv(loc.uVP, false, vp); gl.uniformMatrix4fv(loc.uModel, false, model);
    gl.uniform3fv(loc.uEye, eye); gl.uniform1f(loc.uTime, time); gl.uniform3fv(loc.uTint, tint);
    gl.disableVertexAttribArray(loc.sSeed);

    gl.uniform1f(loc.uMode, 0); bindMesh(band, true); gl.drawElements(gl.TRIANGLES, band.n, gl.UNSIGNED_SHORT, 0);
    bindMesh(setting, true); gl.drawElements(gl.TRIANGLES, setting.n, gl.UNSIGNED_SHORT, 0);

    // gem sits in the setting: girdle slightly above the setting rim
    const gemModel = M.mul(model, M.trans(0, R + 0.40, 0));
    gl.uniformMatrix4fv(loc.uModel, false, gemModel); gl.uniform1f(loc.uMode, 1);
    bindMesh(gem, false); gl.drawArrays(gl.TRIANGLES, 0, gem.n);

    // floating pearls, gems and hoops orbiting the ring
    const T = reduce ? 4 : time;
    ORBITERS.forEach(o => {
      const a = o.ph + T * o.sp, x = Math.cos(a) * o.a, z = Math.sin(a) * o.b, y = o.y + Math.sin(T * 0.8 + o.ph) * 0.14 + scrollP * 0.4;
      const mm = M.mul(M.trans(x, y, z), M.mul(M.rotY(T * 0.6 + o.ph), M.mul(M.rotX(T * 0.4 + o.ph), M.scale(o.s))));
      gl.uniformMatrix4fv(loc.uModel, false, mm);
      if (o.m === 'gem') { gl.uniform1f(loc.uMode, 1); bindMesh(gem, false); gl.drawArrays(gl.TRIANGLES, 0, gem.n); }
      else if (o.m === 'pearl') { gl.uniform1f(loc.uMode, 2); bindMesh(pearl, true); gl.drawElements(gl.TRIANGLES, pearl.n, gl.UNSIGNED_SHORT, 0); }
      else { gl.uniform1f(loc.uMode, 0); bindMesh(hoop, true); gl.drawElements(gl.TRIANGLES, hoop.n, gl.UNSIGNED_SHORT, 0); }
    });

    // sparkles (additive)
    gl.useProgram(sprog); gl.disableVertexAttribArray(loc.aPos); gl.disableVertexAttribArray(loc.aNor);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); gl.depthMask(false);
    gl.uniformMatrix4fv(loc.sVP, false, vp); gl.uniform1f(loc.sTime, reduce ? 3 : time); gl.uniform1f(loc.sScale, dpr * 7.0);
    gl.bindBuffer(gl.ARRAY_BUFFER, sparks.vb); gl.enableVertexAttribArray(loc.sSeed); gl.vertexAttribPointer(loc.sSeed, 1, gl.FLOAT, false, 4, 0);
    gl.drawArrays(gl.POINTS, 0, sparks.n);
    gl.disableVertexAttribArray(loc.sSeed); gl.depthMask(true); gl.disable(gl.BLEND);

    const moving = drag || Math.abs(vy) > 0.0005 || Math.abs(vx) > 0.0005 || Math.abs(tpx - px) > 0.001 || Math.abs(tpy - py) > 0.001;
    if (visible && !document.hidden && (!reduce || moving)) schedule();
  }
  function schedule() { if (!raf && visible) raf = requestAnimationFrame(frame); }

  if ('IntersectionObserver' in window) new IntersectionObserver(es => { visible = es[0].isIntersecting; if (visible) { last = performance.now(); schedule(); } }, { threshold: 0.02 }).observe(canvas);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { last = performance.now(); schedule(); } });
  canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); useFallback(); });
  setTimeout(() => { if (hint) hint.style.opacity = 0; }, 7000);
  idleAt = performance.now() - 5000;
  resize(); schedule();
})();
