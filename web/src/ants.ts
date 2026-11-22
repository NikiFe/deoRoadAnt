import { MercatorCoordinate, type CustomLayerInterface, type CustomRenderMethodInput, type Map as MapLibre } from "maplibre-gl";
import { groupOf } from "./flow";
import type { Road } from "./types";

/**
 * Cars moving through the city during the replay: dots that drive along each street in its direction
 * of travel, on the right-hand side, as many on a street as its traffic in that hour.
 *
 * - The dots are spread so the busiest street at that zoom has one about every 11 px; a street with a
 *   tenth of its traffic has a tenth of the dots. They are not one dot per car: up close a car would
 *   be a pixel, from afar the arterials would be solid.
 * - They move at a steady pace on screen (about 26 px a second at 50 km/h), faster on a motorway,
 *   slower in a residential street, each a little faster or slower than the next.
 * - A dot's place is worked out from a clock and its own random start, not stored: a new hour adds
 *   and removes dots, the ones that stay go on where they were.
 * - Drawn as one batch of points under the map's labels; computed in metres around the city centre,
 *   so they do not shake when zoomed in close (32-bit floats around the whole world would).
 */

const PEAK_PER_LANE = 1300; // vehicles an hour in one direction of the busiest streets
const SPACING_PX = 11;
const PX_PER_S = 26;
const OFFSET_PX = 2.2; // right-hand side of the street's centre line
const MAX_DOTS = 24000;
const MIN_LANE = 40; // a side street with a car every couple of minutes gets no dots: they would read as dust
const MIN_ZOOM = 11.8; // further out the whole city is a few hundred pixels: the colours say it better

const SPEED: Record<string, number> = {
  motorway: 1.9, motorway_link: 1.3, trunk: 1.5, trunk_link: 1.2, primary: 1.2, primary_link: 1,
  secondary: 1.1, secondary_link: 1, tertiary: 1, tertiary_link: 0.9,
};

interface Lane {
  road: number; // index into roads (its flow)
  share: number; // of the street's flow: 0.5 each way, 1 on a one-way street
  x: Float64Array; // mercator, relative to the origin
  y: Float64Array;
  cum: Float64Array; // metres from the lane's start to each point
  len: number;
  rev: boolean; // drives against the drawn line
  speed: number;
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

/** A stable random number for the k-th dot of a lane (so the same dot comes back in the same place). */
function rand(a: number, b: number): number {
  let h = (a * 374761393 + b * 668265263) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

const VERT = `#version 300 es
uniform mat4 u_matrix;
uniform float u_size;
in vec2 a_pos;
void main() {
  gl_Position = u_matrix * vec4(a_pos, 0.0, 1.0);
  gl_PointSize = u_size;
}`;

// a light dot in a dark ring: it reads on the palest and on the deepest street colour
const FRAG = `#version 300 es
precision highp float;
uniform vec4 u_fill;
uniform vec4 u_ring;
uniform float u_size;
out vec4 color;
void main() {
  float r = length(gl_PointCoord * 2.0 - 1.0);
  float px = 2.0 / u_size;
  float edge = 1.0 - smoothstep(1.0 - px, 1.0, r);
  float inner = 1.0 - smoothstep(0.52 - px, 0.52, r);
  vec4 c = mix(u_ring, u_fill, inner);
  color = vec4(c.rgb * c.a, c.a) * edge;
}`;

export class AntsLayer implements CustomLayerInterface {
  id = "r-ants";
  type = "custom" as const;
  renderingMode = "2d" as const;

  private map: MapLibre | null = null;
  private gl: WebGL2RenderingContext | null = null;
  private prog: WebGLProgram | null = null;
  private buf: WebGLBuffer | null = null;
  private vao: WebGLVertexArrayObject | null = null;
  private loc: { matrix: WebGLUniformLocation | null; size: WebGLUniformLocation | null; fill: WebGLUniformLocation | null; ring: WebGLUniformLocation | null } | null = null;

  private ox = 0;
  private oy = 0;
  private mPerUnit = 1; // metres in one mercator unit at the city
  private lanes: Lane[] = [];
  private flows: Float32Array | null = null;
  // the dots in view: lane, start (0..1) and speed factor
  private dLane = new Int32Array(0);
  private dU = new Float32Array(0);
  private dV = new Float32Array(0);
  private n = 0;
  private pos = new Float32Array(0);
  private clock = 0; // screen-pace distance travelled so far, in metres at a speed factor of 1
  private last = 0;
  private timer: ReturnType<typeof setInterval> | null = null;
  private fill = [1, 1, 1, 1];
  private ring = [0.12, 0.12, 0.11, 0.85];
  private still = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  private placed = { zoom: -1, x0: 0, y0: 0, x1: 0, y1: 0 };

  setRoads(roads: Road[]) {
    const c = MercatorCoordinate.fromLngLat([17.255, 49.595]);
    this.ox = c.x;
    this.oy = c.y;
    this.mPerUnit = 1 / c.meterInMercatorCoordinateUnits();
    const lanes: Lane[] = [];
    roads.forEach((r, k) => {
      if (!groupOf(r.p.h) || r.path.length < 2) return;
      const n = r.path.length;
      const x = new Float64Array(n);
      const y = new Float64Array(n);
      const cum = new Float64Array(n);
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      r.path.forEach((p, i) => {
        const m = MercatorCoordinate.fromLngLat(p);
        x[i] = m.x - this.ox;
        y[i] = m.y - this.oy;
        if (i) cum[i] = cum[i - 1] + Math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]) * this.mPerUnit;
        minX = Math.min(minX, x[i]); maxX = Math.max(maxX, x[i]);
        minY = Math.min(minY, y[i]); maxY = Math.max(maxY, y[i]);
      });
      const len = cum[n - 1];
      if (len < 5) return;
      const speed = SPEED[r.p.h] ?? 0.7;
      const base = { road: k, x, y, cum, len, speed, minX, minY, maxX, maxY };
      if (r.p.o) lanes.push({ ...base, share: 1, rev: r.p.o === -1 });
      else {
        lanes.push({ ...base, share: 0.5, rev: false });
        lanes.push({ ...base, share: 0.5, rev: true });
      }
    });
    this.lanes = lanes;
    this.placed.zoom = -1;
    this.place();
  }

  /** Vehicles an hour on each street (aligned to the roads given to setRoads), or null to stop. */
  setFlows(flows: Float32Array | null) {
    this.flows = flows;
    this.placed.zoom = -1;
    this.place();
    if (flows) this.run();
    else {
      this.stop();
      this.map?.triggerRepaint();
    }
  }

  setColors(fill: number[], ring: number[]) {
    this.fill = fill;
    this.ring = ring;
    this.map?.triggerRepaint();
  }

  onAdd(map: MapLibre, gl: WebGL2RenderingContext) {
    this.map = map;
    this.gl = gl;
    const sh = (type: number, src: string) => {
      const s = gl.createShader(type)!;
      gl.shaderSource(s, src);
      gl.compileShader(s);
      return s;
    };
    const p = gl.createProgram()!;
    gl.attachShader(p, sh(gl.VERTEX_SHADER, VERT));
    gl.attachShader(p, sh(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(p);
    this.prog = p;
    this.loc = {
      matrix: gl.getUniformLocation(p, "u_matrix"),
      size: gl.getUniformLocation(p, "u_size"),
      fill: gl.getUniformLocation(p, "u_fill"),
      ring: gl.getUniformLocation(p, "u_ring"),
    };
    this.buf = gl.createBuffer();
    this.vao = gl.createVertexArray();
    gl.bindVertexArray(this.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
    const a = gl.getAttribLocation(p, "a_pos");
    gl.enableVertexAttribArray(a);
    gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    map.on("moveend", this.onMoveEnd);
    this.place();
    this.run();
  }

  onRemove(map: MapLibre, gl: WebGL2RenderingContext) {
    map.off("moveend", this.onMoveEnd);
    this.stop();
    if (this.buf) gl.deleteBuffer(this.buf);
    if (this.vao) gl.deleteVertexArray(this.vao);
    if (this.prog) gl.deleteProgram(this.prog);
    this.map = null;
    this.gl = null;
  }

  private onMoveEnd = () => this.place();

  private metresPerPx(): number {
    const map = this.map!;
    // MapLibre's world is 512 px wide at zoom 0
    return this.mPerUnit / (512 * 2 ** map.getZoom());
  }

  /** Choose the dots for the streets in view (and a margin around it), for this zoom and hour. */
  private place() {
    const map = this.map;
    if (!map || !this.flows) {
      this.n = 0;
      return;
    }
    const b = map.getBounds();
    const nw = MercatorCoordinate.fromLngLat([b.getWest(), b.getNorth()]);
    const se = MercatorCoordinate.fromLngLat([b.getEast(), b.getSouth()]);
    const mx = (se.x - nw.x) * 0.3;
    const my = (se.y - nw.y) * 0.3;
    const x0 = nw.x - this.ox - mx, x1 = se.x - this.ox + mx;
    const y0 = nw.y - this.oy - my, y1 = se.y - this.oy + my;
    const zoom = map.getZoom();
    const pl = this.placed;
    // a small move within the margin keeps the dots it has
    if (pl.zoom >= 0 && Math.abs(pl.zoom - zoom) < 0.4 && pl.zoom < MIN_ZOOM === zoom < MIN_ZOOM && x0 >= pl.x0 - mx * 0.5 && x1 <= pl.x1 + mx * 0.5 && y0 >= pl.y0 - my * 0.5 && y1 <= pl.y1 + my * 0.5) return;
    this.placed = { zoom, x0, y0, x1, y1 };
    // dots per metre for one vehicle an hour
    const perM = 1 / (SPACING_PX * this.metresPerPx() * PEAK_PER_LANE);
    const lanes: number[] = [];
    const us: number[] = [];
    const vs: number[] = [];
    if (zoom < MIN_ZOOM) {
      this.n = 0;
      map.triggerRepaint();
      return;
    }
    this.lanes.forEach((l, li) => {
      if (l.maxX < x0 || l.minX > x1 || l.maxY < y0 || l.minY > y1) return;
      const lane = this.flows![l.road] * l.share;
      if (lane < MIN_LANE) return;
      const want = lane * l.len * perM;
      const whole = Math.floor(want);
      for (let k = 0; k <= whole; k++) {
        // the last dot shows up for the fraction it stands for
        if (k === whole && rand(li, 9999) >= want - whole) break;
        lanes.push(li);
        us.push(rand(li, k));
        vs.push(0.82 + 0.36 * rand(k, li));
      }
    });
    let n = lanes.length;
    if (n > MAX_DOTS) n = MAX_DOTS;
    this.dLane = Int32Array.from(lanes.slice(0, n));
    this.dU = Float32Array.from(us.slice(0, n));
    this.dV = Float32Array.from(vs.slice(0, n));
    this.n = n;
    if (this.pos.length < n * 2) this.pos = new Float32Array(n * 2);
    map.triggerRepaint();
  }

  private run() {
    if (this.timer || !this.map || !this.flows) return;
    // 30 frames a second is smooth for dots this small, and half the work of 60
    if (!this.still) this.timer = setInterval(() => this.n && this.map?.triggerRepaint(), 33);
    this.map.triggerRepaint();
  }

  private stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }

  render(gl: WebGL2RenderingContext | WebGLRenderingContext, args: CustomRenderMethodInput) {
    if (!this.flows || !this.n || !this.prog || !this.map) {
      if (!this.flows) this.stop();
      return;
    }
    const now = performance.now();
    const dt = this.last ? Math.min(0.1, (now - this.last) / 1000) : 0;
    this.last = now;
    const mpp = this.metresPerPx();
    if (!this.still) this.clock += dt * PX_PER_S * mpp;
    const off = (OFFSET_PX * mpp) / this.mPerUnit;
    const pos = this.pos;
    for (let i = 0; i < this.n; i++) {
      const l = this.lanes[this.dLane[i]];
      let d = (this.dU[i] * l.len + this.dV[i] * l.speed * this.clock) % l.len;
      if (l.rev) d = l.len - d;
      const c = l.cum;
      let s = 1;
      while (s < c.length - 1 && c[s] < d) s++;
      const seg = c[s] - c[s - 1] || 1;
      const t = (d - c[s - 1]) / seg;
      let dx = l.x[s] - l.x[s - 1];
      let dy = l.y[s] - l.y[s - 1];
      const dl = Math.hypot(dx, dy) || 1;
      dx /= dl;
      dy /= dl;
      if (l.rev) {
        dx = -dx;
        dy = -dy;
      }
      // the right-hand side of the direction of travel (mercator y grows to the south)
      pos[i * 2] = l.x[s - 1] + (l.x[s] - l.x[s - 1]) * t - dy * off;
      pos[i * 2 + 1] = l.y[s - 1] + (l.y[s] - l.y[s - 1]) * t + dx * off;
    }
    const g = gl as WebGL2RenderingContext;
    // the map's matrix moved to the city centre, so the dots' small coordinates keep their precision
    const m = args.defaultProjectionData.mainMatrix as unknown as ArrayLike<number>;
    const mat = new Float32Array(16);
    for (let k = 0; k < 16; k++) mat[k] = m[k];
    for (let r = 0; r < 4; r++) mat[12 + r] = m[r] * this.ox + m[4 + r] * this.oy + m[12 + r];
    g.useProgram(this.prog);
    g.uniformMatrix4fv(this.loc!.matrix, false, mat);
    const zoom = this.map.getZoom();
    const size = (zoom < 12.5 ? 3.6 : zoom < 14.5 ? 4.4 : 5.2) * devicePixelRatio;
    g.uniform1f(this.loc!.size, size);
    g.uniform4fv(this.loc!.fill, this.fill);
    g.uniform4fv(this.loc!.ring, this.ring);
    g.bindVertexArray(this.vao);
    g.bindBuffer(g.ARRAY_BUFFER, this.buf);
    g.bufferData(g.ARRAY_BUFFER, pos.subarray(0, this.n * 2), g.DYNAMIC_DRAW);
    g.enable(g.BLEND);
    g.blendFunc(g.ONE, g.ONE_MINUS_SRC_ALPHA);
    g.drawArrays(g.POINTS, 0, this.n);
    g.bindVertexArray(null);
  }
}
