// Kuramatic 3D viewer: WebGL2, no dependencies.
// One instanced quad per visible face. Each quad comes from the block's real model (or Kuramatic's colour
// table when no Minecraft textures were imported), with its texture in a per-build atlas, Minecraft's face
// shading and the ambient occlusion computed by the server.
//
// Camera (like Minecraft creative flight):
//   orbit  left-drag rotate, right-drag pan, wheel zooms towards the cursor and keeps going through blocks,
//          W A S D move, Space up, Shift down, E or Ctrl faster, double click: orbit around that block
//   fly    F (or the button): mouse looks around (pointer lock), same keys to fly, wheel = speed, Esc leaves

const VS = `#version 300 es
precision highp float;
precision highp int;
layout(location=0) in uvec4 a_inst;      // x, y, z, quad
layout(location=1) in uvec2 a_extra;     // ambient occlusion (2 bits per corner), flags
uniform mat4 u_mvp;
uniform highp sampler2D u_quads;
uniform float u_maxY;
uniform vec3 u_offset;
out vec2 v_uv; out vec3 v_tint; out vec3 v_avg; out float v_light; flat out int v_mode;
const float LIGHT[4] = float[4](1.0, 0.8, 0.66, 0.54);
vec4 quad(int k) { int id = int(a_inst.w); return texelFetch(u_quads, ivec2((id & 255) * 7 + k, id >> 8), 0); }
vec3 unpack(float c) { int v = int(c); return vec3(float((v >> 16) & 255), float((v >> 8) & 255), float(v & 255)) / 255.0; }
void main() {
  float y = float(a_inst.y);
  // above the cut, or a top face that only shows when the build is cut right there
  if (y > u_maxY || ((a_extra.y & 1u) == 1u && y != u_maxY)) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  uint ao = a_extra.x;
  int d0 = int(ao & 3u), d1 = int((ao >> 2u) & 3u), d2 = int((ao >> 4u) & 3u), d3 = int((ao >> 6u) & 3u);
  // split the quad along its brighter diagonal, as Minecraft does, so shadows fade smoothly
  int corner = d0 + d2 > d1 + d3 ? int[4](0, 1, 3, 2)[gl_VertexID] : int[4](1, 0, 2, 3)[gl_VertexID];
  vec4 p = quad(corner);
  vec4 uvA = quad(4), uvB = quad(5), m = quad(6);
  v_uv = corner == 0 ? uvA.xy : corner == 1 ? uvA.zw : corner == 2 ? uvB.xy : uvB.zw;
  v_light = m.x * LIGHT[int((ao >> (2u * uint(corner))) & 3u)];
  v_tint = unpack(m.y); v_avg = unpack(m.z); v_mode = int(m.w);
  gl_Position = u_mvp * vec4(vec3(a_inst.xyz) + p.xyz - u_offset, 1.0);
}`;

const FS = `#version 300 es
precision highp float;
uniform sampler2D u_atlas;
uniform vec2 u_atlasSize;
in vec2 v_uv; in vec3 v_tint; in vec3 v_avg; in float v_light; flat in int v_mode;
out vec4 o;
void main() {
  vec4 t = texture(u_atlas, v_uv / u_atlasSize);
  if (v_mode == 1 && t.a < 0.5) discard;                       // cut-out: leaves, flowers, rails...
  if (v_mode == 2 && t.a < 0.02) discard;
  // texture pixels per screen pixel: far away the texture fades to its average colour (no shimmering)
  float texels = max(length(dFdx(v_uv)), length(dFdy(v_uv)));
  vec3 col = mix(t.rgb * v_tint, v_avg, smoothstep(1.0, 3.0, texels));
  o = vec4(col * v_light, v_mode == 2 ? t.a : 1.0);
}`;

function compile(gl, type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
  return s;
}
function program(gl) {
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, VS));
  gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, FS));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  return p;
}

// ---------------------------------------------------------------- small vector / matrix helpers
const FOV = Math.PI / 4;
const live = new Set();                         // viewers on the page now
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const scale = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = a => { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
function perspective(fov, aspect, near, far) {
  const f = 1 / Math.tan(fov / 2), nf = 1 / (near - far);
  return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
}
function lookAt(eye, at) {
  const z = norm(sub(eye, at)), x = norm(cross([0, 1, 0], z)), y = cross(z, x);
  return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
    -(x[0] * eye[0] + x[1] * eye[1] + x[2] * eye[2]), -(y[0] * eye[0] + y[1] * eye[1] + y[2] * eye[2]),
    -(z[0] * eye[0] + z[1] * eye[1] + z[2] * eye[2]), 1];
}
function mul(a, b) {
  const o = new Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
    o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
  }
  return o;
}
// direction the camera looks at for a yaw / pitch (pitch > 0 looks down)
const viewDir = (yaw, pitch) => [-Math.cos(pitch) * Math.sin(yaw), -Math.sin(pitch), -Math.cos(pitch) * Math.cos(yaw)];

// ---------------------------------------------------------------- data
export function parse(buf) {
  const magic = new TextDecoder().decode(new Uint8Array(buf, 0, 4));
  if (magic !== 'KRV3') throw new Error('bad preview data');
  const dv = new DataView(buf);
  const hlen = dv.getUint32(4, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, hlen)));
  const n = header.count;
  let off = 8 + hlen;
  const take = (Type, count, bytes) => { const a = new Type(buf.slice(off, off + count * bytes)); off += count * bytes; return a; };
  const quads = take(Float32Array, header.quads * 28, 4);
  const d = { header, quads, xs: take(Uint16Array, n, 2), ys: take(Uint16Array, n, 2), zs: take(Uint16Array, n, 2),
    qs: take(Uint16Array, n, 2), ao: take(Uint8Array, n, 1), flags: take(Uint8Array, n, 1) };
  d.atlas = new Blob([new Uint8Array(buf, off, header.atlas.bytes)], { type: 'image/png' });
  return d;
}

// interleaved instance data (u16 x, y, z, quad, u8 ao, flags = 10 bytes), opaque and see-through apart
function instances(d) {
  const n = d.header.count, mode = q => d.quads[q * 28 + 27];
  let ct = 0;
  for (let i = 0; i < n; i++) if (mode(d.qs[i]) === 2) ct++;
  const make = count => { const b = new ArrayBuffer(count * 10); return { b, u16: new Uint16Array(b), u8: new Uint8Array(b), k: 0 }; };
  const opaque = make(n - ct), glass = make(ct);
  for (let i = 0; i < n; i++) {
    const t = mode(d.qs[i]) === 2 ? glass : opaque, k = t.k++;
    t.u16[k * 5] = d.xs[i]; t.u16[k * 5 + 1] = d.ys[i]; t.u16[k * 5 + 2] = d.zs[i]; t.u16[k * 5 + 3] = d.qs[i];
    t.u8[k * 10 + 8] = d.ao[i]; t.u8[k * 10 + 9] = d.flags[i];
  }
  return { opaque: opaque.b, glass: glass.b, nOpaque: n - ct, nGlass: ct };
}

// centre of every see-through face, in grid coordinates
function centres(data, count, quads) {
  const mid = new Float32Array(count * 3);
  for (let i = 0; i < count; i++) {
    const q = data[i * 5 + 3] * 28;
    for (let a = 0; a < 3; a++) mid[i * 3 + a] = data[i * 5 + a] + (quads[q + a] + quads[q + 4 + a] + quads[q + 8 + a] + quads[q + 12 + a]) / 4;
  }
  return mid;
}

function quadTexture(gl, quads, count) {
  const rows = Math.max(1, Math.ceil(count / 256)), width = 256 * 7;
  const data = new Float32Array(width * rows * 4);
  for (let q = 0; q < count; q++) data.set(quads.subarray(q * 28, q * 28 + 28), ((q >> 8) * width + (q & 255) * 7) * 4);
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, width, rows, 0, gl.RGBA, gl.FLOAT, data);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  return tex;
}

async function atlasTexture(gl, blob) {
  const img = await createImageBitmap(blob, { premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
  const tex = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, img);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  return tex;
}

// ---------------------------------------------------------------- viewer
// E as well as Ctrl: in a normal tab (not full screen, not the installed app) Ctrl+W closes it
const KEYS = { KeyW: 'f', ArrowUp: 'f', KeyS: 'b', ArrowDown: 'b', KeyA: 'l', ArrowLeft: 'l', KeyD: 'r',
  ArrowRight: 'r', Space: 'u', ShiftLeft: 'd', ShiftRight: 'd', KeyE: 'fast',
  ControlLeft: 'fast', ControlRight: 'fast' };

class Viewer {
  constructor(el) {
    this.el = el;
    this.canvas = el.querySelector('canvas');
    this.gl = this.canvas.getContext('webgl2', { antialias: true, premultipliedAlpha: false, alpha: true });
    if (!this.gl) throw Object.assign(new Error('webgl'), { code: 'webgl' });
    this.mode = 'orbit';
    this.yaw = -0.72; this.pitch = 0.5; this.dist = 50; this.target = [0, 0, 0];
    this.eye = [0, 0, 0]; this.flySpeed = 10;
    this.keys = new Set();
    this.spin = false; this.dirty = true; this.maxY = 1e9; this.last = 0;
    this.ac = new AbortController();                // document listeners, removed when the viewer goes
  }

  // the page was swapped: stop, drop the document listeners and free the GPU and the block data
  destroy() {
    if (this.destroyed) return;
    this.destroyed = true;
    this.ac.abort();
    this.ro?.disconnect();
    this.keys.clear();
    if (document.pointerLockElement === this.canvas) document.exitPointerLock();
    this.gl?.getExtension('WEBGL_lose_context')?.loseContext();
    this.solidBits = this.solidSet = this.layers = null;
    live.delete(this);
  }

  async load(url) {
    const res = await fetch(url, { credentials: 'same-origin', signal: this.ac.signal });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const d = parse(await res.arrayBuffer());
    if (this.destroyed) return;
    const gl = this.gl;
    const [sx, sy, sz] = d.header.size;
    this.size = [sx, sy, sz];
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    // occupied cells, for picking what is under the cursor
    const cells = sx * sy * sz;
    this.solidBits = cells <= 400e6 ? new Uint8Array(Math.ceil(cells / 8)) : null;
    this.solidSet = this.solidBits ? null : new Set();
    for (let i = 0; i < d.header.count; i++) {
      const x = d.xs[i], y = d.ys[i], z = d.zs[i];
      if (x < lo[0]) lo[0] = x; if (x > hi[0]) hi[0] = x;
      if (y < lo[1]) lo[1] = y; if (y > hi[1]) hi[1] = y;
      if (z < lo[2]) lo[2] = z; if (z > hi[2]) hi[2] = z;
      const k = (y * sz + z) * sx + x;
      if (this.solidBits) this.solidBits[k >> 3] |= 1 << (k & 7); else this.solidSet.add(k);
    }
    this.offset = [(lo[0] + hi[0] + 1) / 2, (lo[1] + hi[1] + 1) / 2, (lo[2] + hi[2] + 1) / 2];
    this.radius = Math.max(2, Math.hypot(hi[0] - lo[0] + 1, hi[1] - lo[1] + 1, hi[2] - lo[2] + 1) / 2);
    this.flySpeed = Math.max(6, this.radius * 0.35);
    this.prog = program(gl);
    this.u = {};
    for (const name of ['u_mvp', 'u_quads', 'u_atlas', 'u_atlasSize', 'u_maxY', 'u_offset']) {
      this.u[name] = gl.getUniformLocation(this.prog, name);
    }
    this.quadTex = quadTexture(gl, d.quads, d.header.quads);
    this.atlasTex = await atlasTexture(gl, d.atlas);
    if (this.destroyed) return;
    this.atlasSize = [d.header.atlas.w, d.header.atlas.h];
    const inst = instances(d);
    const vao = (buffer, count) => {
      const v = gl.createVertexArray();
      gl.bindVertexArray(v);
      const b = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, b);
      gl.bufferData(gl.ARRAY_BUFFER, buffer, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribIPointer(0, 4, gl.UNSIGNED_SHORT, 10, 0); gl.vertexAttribDivisor(0, 1);
      gl.enableVertexAttribArray(1); gl.vertexAttribIPointer(1, 2, gl.UNSIGNED_BYTE, 10, 8); gl.vertexAttribDivisor(1, 1);
      gl.bindVertexArray(null);
      return { vao: v, count, buffer: b };
    };
    this.layers = [vao(inst.opaque, inst.nOpaque), vao(inst.glass, inst.nGlass)];
    const data = new Uint16Array(inst.glass);
    Object.assign(this.layers[1], { data, mid: centres(data, inst.nGlass, d.quads), out: new Uint16Array(data.length),
      bucket: new Uint16Array(inst.nGlass), from: null, next: 0 });
    this.reset();
    this.setupLayerSlider(sy);
    this.el.classList.add('ready');
    this.loop = this.loop.bind(this);
    requestAnimationFrame(this.loop);
  }

  isSolid(x, y, z) {
    const [sx, , sz] = this.size, k = (y * sz + z) * sx + x;
    return this.solidBits ? (this.solidBits[k >> 3] >> (k & 7)) & 1 : this.solidSet.has(k);
  }

  reset() {
    this.setMode('orbit');
    this.yaw = -0.72; this.pitch = 0.5;
    this.target = [0, -this.radius * 0.06, 0];
    const aspect = this.canvas.clientWidth / Math.max(1, this.canvas.clientHeight) || 1.6;
    const fit = aspect < 1 ? 0.95 / aspect : 0.95;
    this.dist = Math.max(4, this.radius / Math.sin(FOV / 2) * 0.72 * fit);
    this.dirty = true;
  }

  setupLayerSlider(sy) {
    const input = this.el.querySelector('[data-v="layer"]');
    const out = this.el.querySelector('[data-v="layer-out"]');
    if (!input) return;
    input.max = String(Math.max(0, sy - 1));
    input.value = input.max;
    const show = () => {
      const v = +input.value;
      this.maxY = v >= sy - 1 ? 1e9 : v;
      if (out) out.textContent = v >= sy - 1 ? `${sy}/${sy}` : `${v + 1}/${sy}`;
      this.dirty = true;
    };
    input.addEventListener('input', show);
    show();
  }

  resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(1, Math.round(this.canvas.clientWidth * dpr));
    const h = Math.max(1, Math.round(this.canvas.clientHeight * dpr));
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w; this.canvas.height = h; this.dirty = true;
    }
  }

  // camera position and the point it looks at, in "centred" coordinates
  pose() {
    const dir = viewDir(this.yaw, this.pitch);
    if (this.mode === 'fly') return { eye: this.eye, at: add(this.eye, dir), dir };
    return { eye: sub(this.target, scale(dir, this.dist)), at: this.target, dir };
  }

  matrices() {
    const { eye, at } = this.pose();
    const aspect = this.canvas.width / this.canvas.height;
    const near = this.mode === 'fly' ? 0.05 : Math.min(2, Math.max(0.02, this.dist * 0.01));
    const far = (this.mode === 'fly' ? Math.hypot(...eye) : this.dist) + this.radius * 6 + 500;
    return mul(perspective(FOV, aspect, near, far), lookAt(eye, at));
  }

  // See-through faces are drawn from far to near: otherwise the ones behind paint over the ones in front.
  // In big builds sorting takes a while, so on the move it rests four times what the last one took.
  sortGlass(now) {
    const { count, data, mid, out, bucket, buffer, from, next } = this.layers[1], gl = this.gl;
    const [x, y, z] = add(this.pose().eye, this.offset);
    if (count < 2 || (from && from[0] === x && from[1] === y && from[2] === z)) return;
    const start = performance.now();
    if (!now && start < next) { this.dirty = true; return; }
    const reach = Math.hypot(x - this.offset[0], y - this.offset[1], z - this.offset[2]) + this.radius + 2;   // farther than any face
    const step = 65535 / reach, places = new Uint32Array(65537);
    for (let i = 0; i < count; i++) {
      const dx = mid[i * 3] - x, dy = mid[i * 3 + 1] - y, dz = mid[i * 3 + 2] - z;
      bucket[i] = Math.max(0, 65535 - Math.sqrt(dx * dx + dy * dy + dz * dz) * step);
      places[bucket[i] + 1]++;
    }
    for (let b = 0; b < 65536; b++) places[b + 1] += places[b];
    for (let i = 0; i < count; i++) {
      const to = places[bucket[i]]++ * 5, k = i * 5;
      out[to] = data[k]; out[to + 1] = data[k + 1]; out[to + 2] = data[k + 2]; out[to + 3] = data[k + 3]; out[to + 4] = data[k + 4];
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, out);
    const end = performance.now();
    Object.assign(this.layers[1], { from: [x, y, z], next: end + 4 * (end - start) });
  }

  draw(clear = [0, 0, 0, 0]) {
    const gl = this.gl;
    this.resize();
    this.sortGlass();
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(...clear);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.useProgram(this.prog);
    gl.uniformMatrix4fv(this.u.u_mvp, false, this.matrices());
    gl.uniform1f(this.u.u_maxY, this.maxY);
    gl.uniform3f(this.u.u_offset, ...this.offset);
    gl.uniform2f(this.u.u_atlasSize, ...this.atlasSize);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.quadTex);
    gl.uniform1i(this.u.u_quads, 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.atlasTex);
    gl.uniform1i(this.u.u_atlas, 1);
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);                  // overlays (grass sides) sit exactly on their block's face
    gl.disable(gl.CULL_FACE);
    const [solid, glass] = this.layers;
    gl.disable(gl.BLEND); gl.depthMask(true);
    if (solid.count) { gl.bindVertexArray(solid.vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, solid.count); }
    if (glass.count) {
      gl.enable(gl.BLEND); gl.depthMask(false);
      gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.bindVertexArray(glass.vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, glass.count);
      gl.depthMask(true);
    }
    gl.bindVertexArray(null);
  }

  move(dt) {
    const k = this.keys;
    if (!['f', 'b', 'l', 'r', 'u', 'd'].some(x => k.has(x))) return false;
    const speed = (this.mode === 'fly' ? this.flySpeed : Math.max(4, this.dist * 0.6)) * (k.has('fast') ? 3 : 1) * dt;
    const fwd = [-Math.sin(this.yaw), 0, -Math.cos(this.yaw)], right = [Math.cos(this.yaw), 0, -Math.sin(this.yaw)];
    let m = [0, 0, 0];
    if (k.has('f')) m = add(m, fwd);
    if (k.has('b')) m = sub(m, fwd);
    if (k.has('r')) m = add(m, right);
    if (k.has('l')) m = sub(m, right);
    if (k.has('u')) m[1] += 1;
    if (k.has('d')) m[1] -= 1;
    m = scale(norm(m), speed);
    if (this.mode === 'fly') this.eye = add(this.eye, m); else this.target = add(this.target, m);
    return true;
  }

  loop(t) {
    if (this.destroyed || !this.canvas.isConnected) { this.destroy(); return; }   // the page was swapped
    const dt = this.last ? Math.min(0.1, (t - this.last) / 1000) : 0;
    this.last = t;
    if (this.spin && this.mode === 'orbit') { this.yaw += dt * 0.35; this.dirty = true; }
    if (this.move(dt)) this.dirty = true;
    if (this.dirty) { this.dirty = false; this.draw(); }
    requestAnimationFrame(this.loop);
  }

  // first block under a screen point (DDA through the voxel grid), in centred coordinates
  // direction of the ray from the eye through a screen point
  ray(clientX, clientY) {
    const r = this.canvas.getBoundingClientRect();
    const nx = ((clientX - r.left) / r.width) * 2 - 1, ny = 1 - ((clientY - r.top) / r.height) * 2;
    const { dir } = this.pose();
    const right = norm(cross(dir, [0, 1, 0])), up = cross(right, dir);
    const th = Math.tan(FOV / 2), aspect = r.width / r.height;
    return norm(add(dir, add(scale(right, nx * th * aspect), scale(up, ny * th))));
  }

  pick(clientX, clientY) {
    if (!this.size) return null;
    const { eye } = this.pose();
    const ray = this.ray(clientX, clientY);
    const [sx, sy, sz] = this.size;
    let p = add(eye, this.offset);                       // grid coordinates
    // jump to the bounding box first
    let tmin = 0, tmax = Infinity;
    for (let i = 0; i < 3; i++) {
      const s = [sx, sy, sz][i];
      if (Math.abs(ray[i]) < 1e-9) { if (p[i] < 0 || p[i] > s) return null; continue; }
      let t1 = (0 - p[i]) / ray[i], t2 = (s - p[i]) / ray[i];
      if (t1 > t2) [t1, t2] = [t2, t1];
      tmin = Math.max(tmin, t1); tmax = Math.min(tmax, t2);
    }
    if (tmin > tmax) return null;
    p = add(p, scale(ray, tmin + 1e-4));
    const cell = p.map(Math.floor), step = ray.map(v => (v > 0 ? 1 : -1));
    const tDelta = ray.map(v => Math.abs(1 / (v || 1e-9)));
    const tNext = ray.map((v, i) => (v > 0 ? cell[i] + 1 - p[i] : p[i] - cell[i]) * tDelta[i]);
    for (let n = 0; n < 4000; n++) {
      if (cell[0] < 0 || cell[1] < 0 || cell[2] < 0 || cell[0] >= sx || cell[1] >= sy || cell[2] >= sz) return null;
      if (cell[1] <= this.maxY && this.isSolid(cell[0], cell[1], cell[2])) {
        return sub(add(cell, [0.5, 0.5, 0.5]), this.offset);
      }
      const a = tNext[0] < tNext[1] ? (tNext[0] < tNext[2] ? 0 : 2) : (tNext[1] < tNext[2] ? 1 : 2);
      cell[a] += step[a]; tNext[a] += tDelta[a];
    }
    return null;
  }

  // Zoom towards what is under the cursor. Close to a surface it keeps a minimum step, so the camera
  // goes on through the build instead of stopping in front of it; zooming out has no practical limit.
  zoom(notches, clientX, clientY) {
    if (!notches) return;
    const { eye, dir } = this.pose();
    const ray = this.ray(clientX, clientY);
    const hit = notches > 0 ? this.pick(clientX, clientY) : null;
    const focus = hit ? Math.hypot(...sub(hit, eye)) : this.dist;
    const step = notches > 0
      ? Math.max(focus * (1 - Math.exp(-0.12 * notches)), 0.35 * notches)
      : -focus * (Math.exp(-0.12 * notches) - 1);
    const along = step * (ray[0] * dir[0] + ray[1] * dir[1] + ray[2] * dir[2]);
    this.dist = Math.max(1, Math.min(this.radius * 200 + 5000, this.dist - along));
    this.target = add(add(eye, scale(ray, step)), scale(dir, this.dist));
    this.dirty = true;
  }

  setMode(mode) {
    if (mode === this.mode) return;
    const { eye, dir } = this.pose();
    if (mode === 'fly') {
      this.eye = eye;
    } else {
      this.dist = Math.max(4, this.radius * 0.6);
      this.target = add(eye, scale(dir, this.dist));
      if (document.pointerLockElement === this.canvas) document.exitPointerLock();
    }
    this.mode = mode;
    this.el.classList.toggle('flying', mode === 'fly');
    this.el.querySelector('[data-v="fly"]')?.setAttribute('aria-pressed', String(mode === 'fly'));
    this.dirty = true;
  }

  async capture() {
    const bg = getComputedStyle(document.documentElement).getPropertyValue('--surface-2').trim() || '#1d222b';
    const c = /^#([0-9a-f]{6})$/i.exec(bg) ? parseInt(bg.slice(1), 16) : 0x1d222b;
    this.sortGlass(true);
    this.draw([(c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255, 1]);
    return new Promise(resolve => this.canvas.toBlob(b => { this.dirty = true; resolve(b); }, 'image/png'));
  }

  controls() {
    const c = this.canvas, el = this.el, pointers = new Map();
    let pinch = null;
    el.tabIndex = 0;
    const pan = (dx, dy) => {
      const s = this.dist * 0.0016;
      const { dir } = this.pose();
      const right = norm(cross(dir, [0, 1, 0])), up = cross(right, dir);
      this.target = add(this.target, add(scale(right, -dx * s), scale(up, dy * s)));
    };
    const look = (dx, dy, k) => {
      this.yaw -= dx * k;
      this.pitch = Math.max(-1.55, Math.min(1.55, this.pitch + dy * k));
    };
    c.addEventListener('pointerdown', e => {
      el.focus({ preventScroll: true });
      if (this.mode === 'fly' && document.pointerLockElement !== c && e.pointerType === 'mouse') {
        c.requestPointerLock?.();
        return;
      }
      c.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, button: e.button });
      pinch = null;
    });
    c.addEventListener('pointermove', e => {
      if (document.pointerLockElement === c) { look(e.movementX, e.movementY, 0.0025); this.dirty = true; return; }
      const p = pointers.get(e.pointerId);
      if (!p) return;
      const dx = e.clientX - p.x, dy = e.clientY - p.y;
      p.x = e.clientX; p.y = e.clientY;
      if (pointers.size === 1) {
        if (this.mode === 'fly') look(dx, dy, 0.005);
        else if (p.button === 2 || p.button === 1) pan(dx, dy);
        else look(dx, dy, 0.008);
      } else if (pointers.size === 2 && this.mode === 'orbit') {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y), mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
        if (pinch) {
          this.zoom(Math.log(d / pinch.d) * 8, mx, my);
          pan(mx - pinch.mx, my - pinch.my);
        }
        pinch = { d, mx, my };
      }
      this.dirty = true;
    });
    const up = e => { pointers.delete(e.pointerId); pinch = null; };
    c.addEventListener('pointerup', up);
    c.addEventListener('pointercancel', up);
    c.addEventListener('contextmenu', e => e.preventDefault());
    c.addEventListener('wheel', e => {
      e.preventDefault();
      const notches = -e.deltaY / (e.deltaMode === 1 ? 3 : e.deltaMode === 2 ? 0.3 : 100);
      if (this.mode === 'fly') {
        this.flySpeed = Math.max(0.5, Math.min(2000, this.flySpeed * Math.exp(notches * 0.15)));
        return;
      }
      this.zoom(notches, e.clientX, e.clientY);
    }, { passive: false });
    c.addEventListener('dblclick', e => {
      const hit = this.pick(e.clientX, e.clientY);
      if (!hit) return;
      if (this.mode === 'fly') this.setMode('orbit');
      this.dist = Math.max(3, Math.hypot(...sub(this.pose().eye, hit)) * 0.6);
      this.target = hit;
      this.dirty = true;
    });
    const active = () => document.activeElement === el || document.pointerLockElement === c;
    const key = down => e => {
      if (down && e.code === 'Escape' && document.fullscreenElement === el) {   // keyboardLock hands Esc to the page
        document.exitPointerLock();
        document.exitFullscreen();
        return;
      }
      if (!active() || e.altKey || e.metaKey) return;
      if (down && e.code === 'KeyF') { this.setMode(this.mode === 'fly' ? 'orbit' : 'fly'); e.preventDefault(); return; }
      const k = KEYS[e.code];
      if (!k) return;
      e.preventDefault();
      if (down) this.keys.add(k); else this.keys.delete(k);
    };
    const signal = this.ac.signal;
    document.addEventListener('keydown', key(true), { signal });
    document.addEventListener('keyup', key(false), { signal });
    el.addEventListener('blur', () => { if (document.pointerLockElement !== c) this.keys.clear(); });
    document.addEventListener('pointerlockchange', () => { if (document.pointerLockElement !== c) this.keys.clear(); }, { signal });
    el.querySelector('[data-v="reset"]')?.addEventListener('click', () => this.reset());
    const spin = el.querySelector('[data-v="spin"]');
    spin?.addEventListener('click', () => { this.spin = !this.spin; spin.setAttribute('aria-pressed', String(this.spin)); });
    el.querySelector('[data-v="fly"]')?.addEventListener('click', () => {
      this.setMode(this.mode === 'fly' ? 'orbit' : 'fly');
      el.focus({ preventScroll: true });
    });
    const help = el.querySelector('.viewer-help');
    el.querySelector('[data-v="help"]')?.addEventListener('click', () => { if (help) help.hidden = !help.hidden; });
    el.querySelector('[data-v="full"]')?.addEventListener('click', () => {
      if (document.fullscreenElement) document.exitFullscreen();
      else el.requestFullscreen?.({ keyboardLock: 'browser' });      // Firefox: Ctrl+W reaches the page too
    });
    el.querySelector('[data-v="capture"]')?.addEventListener('click', async () => {
      const blob = await this.capture();
      if (blob) el.dispatchEvent(new CustomEvent('kuramatic:capture', { detail: blob, bubbles: true }));
    });
    this.ro = new ResizeObserver(() => { this.dirty = true; });
    this.ro.observe(el);
  }
}

export function mount(el) {
  if (el._viewer || !el.dataset.viewer) return el._viewer;
  const fail = msg => {
    el.classList.add('ready');
    const box = document.createElement('div');
    box.className = 'viewer-error';
    box.textContent = msg;
    el.querySelector('.viewer-bar')?.remove();
    el.appendChild(box);
  };
  try {
    const v = new Viewer(el);
    el._viewer = v;
    v.controls();
    live.add(v);
    v.load(el.dataset.viewer).catch(() => { if (!v.destroyed) fail(el.dataset.msgError || ''); });
    return v;
  } catch (e) {
    fail(e.code === 'webgl' ? (el.dataset.msgWebgl || '') : (el.dataset.msgError || ''));
    return null;
  }
}

// viewers are created when they come into sight; a page swap ends them all (app.js, kuramatic:leave)
let io = null;
function mountVisible() {
  io?.disconnect();
  io = new IntersectionObserver(entries => {
    for (const e of entries) if (e.isIntersecting && e.target.offsetWidth) { mount(e.target); io.unobserve(e.target); }
  });
  document.querySelectorAll('[data-viewer]').forEach(el => { if (el.dataset.viewer) io.observe(el); });
}

window.KuramaticViewer = { mount };
mountVisible();
document.addEventListener('kuramatic:shown', e => e.target.querySelectorAll?.('[data-viewer]').forEach(el => mount(el)));
document.addEventListener('kuramatic:page', mountVisible);
document.addEventListener('kuramatic:leave', () => {
  io?.disconnect();
  [...live].forEach(v => v.destroy());
});
