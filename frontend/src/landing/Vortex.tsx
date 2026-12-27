/* Halftone vortex: two streams of dots, old and new, turning around one eye. */
import { useEffect, useRef } from "react";
import { useTheme } from "../theme";

const VERT = `#version 300 es
void main(){ vec2 p = vec2((gl_VertexID<<1)&2, gl_VertexID&2); gl_Position = vec4(p*2.0-1.0, 0.0, 1.0); }`;

const FRAG = `#version 300 es
precision highp float;
uniform vec2 res, eye;
uniform float time, dpr;
uniform vec3 ink;
out vec4 o;

float band(float x, float w){ return exp(-(x*x)/(w*w)); }

float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }

// A spiral whose eye sits at the right edge, so only sweeping arcs are ever visible.
float field(vec2 p){
  vec2 q = (p - eye * res) / res.y;
  q = mat2(0.88, -0.47, 0.47, 0.88) * q;
  q.x *= 0.86;
  float r = length(q), a = atan(q.y, q.x);
  float l = log(r + 0.12);
  float warp = 0.35 * sin(3.0 * r - a + time * 0.1);
  float arms = sin(a + 4.2 * l + warp - time * 0.14);
  float reach = 0.92 + 0.16 * sin(a * 2.0 + 1.7) + 0.07 * sin(a * 5.0 - time * 0.09);
  float env = smoothstep(reach, reach * 0.34, r);
  float v = env * (0.78 + 0.62 * arms);
  // Three thin paper-coloured streaks follow the arms.
  v -= 0.95 * band(sin(0.5 * (a + 4.2 * l + warp - time * 0.14) - 0.55), 0.035) * smoothstep(0.1, 0.3, r);
  v -= 0.75 * band(sin(a + 5.6 * l - time * 0.11 + 2.2), 0.06) * smoothstep(0.2, 0.45, r);
  v += 0.55 * band(r - 0.12, 0.13);
  return clamp(v, 0.0, 1.0);
}

void main(){
  vec2 px = vec2(gl_FragCoord.x, res.y - gl_FragCoord.y);
  float cell = 6.0 * dpr;
  vec2 id = floor(px / cell);
  vec2 c = (id + 0.5) * cell;
  float v = field(c) * smoothstep(0.1, 0.46, c.x / res.x) * smoothstep(1.0, 0.8, c.y / res.y);
  // Sparse areas break into loose grains instead of fading evenly.
  float h = hash(id);
  if (v < 0.3) v = h < v / 0.3 ? 0.07 + 0.2 * hash(id + 7.0) : 0.0;
  vec2 d = abs(px - c) / cell;
  float dist = mix(length(d), max(d.x, d.y), 0.65);
  float rad = sqrt(v) * 0.62;
  float al = v < 0.015 ? 0.0 : 1.0 - smoothstep(rad - 0.08, rad + 0.04, dist);
  o = vec4(ink * al, al);
}`;

export function Vortex() {
  const canvas = useRef<HTMLCanvasElement>(null);
  const mode = useTheme();

  useEffect(() => {
    const el = canvas.current!;
    const gl = el.getContext("webgl2", { antialias: false, premultipliedAlpha: true });
    if (!gl) { el.classList.add("no-webgl"); return; }
    const shader = (type: number, src: string) => { const s = gl.createShader(type)!; gl.shaderSource(s, src); gl.compileShader(s); return s; };
    const prog = gl.createProgram()!;
    gl.attachShader(prog, shader(gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, shader(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { el.classList.add("no-webgl"); return; }
    gl.useProgram(prog);
    const u = (n: string) => gl.getUniformLocation(prog, n);
    const dot = mode === "dark" ? [0.91, 0.91, 0.89] : [0.04, 0.045, 0.05];
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let dpr = 1, frame = 0, visible = true;
    const pointer = { x: 0, y: 0, tx: 0, ty: 0 };

    const draw = (t: number) => {
      pointer.x += (pointer.tx - pointer.x) * 0.05; pointer.y += (pointer.ty - pointer.y) * 0.05;
      gl.uniform2f(u("eye"), 0.9 + pointer.x * 0.025, 0.4 + pointer.y * 0.025);
      gl.uniform1f(u("time"), still ? 0 : t / 1000);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      el.width = Math.max(1, Math.round(el.clientWidth * dpr));
      el.height = Math.max(1, Math.round(el.clientHeight * dpr));
      gl.viewport(0, 0, el.width, el.height);
      gl.uniform2f(u("res"), el.width, el.height);
      gl.uniform1f(u("dpr"), dpr);
      gl.uniform3f(u("ink"), dot[0], dot[1], dot[2]);
      draw(performance.now());
    };
    const loop = (t: number) => { draw(t); frame = visible ? requestAnimationFrame(loop) : 0; };
    const move = (e: PointerEvent) => { pointer.tx = e.clientX / window.innerWidth - 0.5; pointer.ty = e.clientY / window.innerHeight - 0.5; };

    resize();
    const ro = new ResizeObserver(resize); ro.observe(el);
    const io = new IntersectionObserver(([e]) => {
      visible = e.isIntersecting;
      if (visible && !still && !frame) frame = requestAnimationFrame(loop);
    });
    io.observe(el);
    if (!still) window.addEventListener("pointermove", move);
    return () => { visible = false; cancelAnimationFrame(frame); ro.disconnect(); io.disconnect(); window.removeEventListener("pointermove", move); };
  }, [mode]);

  return <canvas ref={canvas} className="vortex" aria-hidden="true" />;
}
