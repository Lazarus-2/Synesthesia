"use client";

import React, { useEffect, useRef, useState } from "react";
import { useAnalysisStore } from "../../store/useAnalysisStore";
import { usePlayerStore } from "../../store/usePlayerStore";
import { getMasterAnalyserNode } from "../../lib/audioGraph";
import { NOTES, SCRIABIN_COLORS, hexToRgb, parseChordSymbol } from "../../lib/music";

export const CIRCLE_OF_FIFTHS_ORDER = [0, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10, 5] as const;

export function extractCircleOfFifthsChroma(
  fftBytes: Uint8Array,
  sampleRate: number,
  fftSize: number
): Float32Array {
  const semitoneMax = new Float32Array(12);

  if (fftBytes.length > 1 && sampleRate > 0 && fftSize > 0) {
    for (let k = 1; k < fftBytes.length; k++) {
      const freq = (k * sampleRate) / fftSize;
      if (freq < 27.5 || freq > 4186.0) continue;
      const midi = Math.round(69 + 12 * Math.log2(freq / 440.0));
      const pc = ((midi % 12) + 12) % 12;
      const mag = fftBytes[k] / 255.0;
      if (mag > semitoneMax[pc]) {
        semitoneMax[pc] = mag;
      }
    }
  }

  const cofChroma = new Float32Array(12);
  for (let i = 0; i < 12; i++) {
    const pc = CIRCLE_OF_FIFTHS_ORDER[i];
    cofChroma[i] = Math.max(0.0, Math.min(1.0, semitoneMax[pc]));
  }
  return cofChroma;
}

interface WebGpuVisualizerProps {
  analyserNode?: AnalyserNode | null;
  className?: string;
  style?: React.CSSProperties;
}

// WGSL Source for WebGPU Tier 1
const WGSL_SOURCE = /* wgsl */ `
struct Uniforms {
  resolution: vec2<f32>,
  time: f32,
  pad0: f32,
  camera_pos: vec3<f32>,
  pad1: f32,
  camera_target: vec3<f32>,
  pad2: f32,
  chroma: array<vec4<f32>, 3>,
};

@group(0) @binding(0) var<uniform> u: Uniforms;

struct VertexOutput {
  @builtin(position) position: vec4<f32>,
  @location(0) uv: vec2<f32>,
};

@vertex
fn vs_main(@builtin(vertex_index) vertex_index: u32) -> VertexOutput {
  var out: VertexOutput;
  var pos = array<vec2<f32>, 3>(
    vec2<f32>(-1.0, -1.0),
    vec2<f32>( 3.0, -1.0),
    vec2<f32>(-1.0,  3.0)
  );
  let p = pos[vertex_index];
  out.position = vec4<f32>(p, 0.0, 1.0);
  out.uv = p;
  return out;
}

const PI: f32 = 3.14159265358979323846;
const TWO_PI: f32 = 6.28318530717958647692;

fn get_chroma_energy(semitone: i32) -> f32 {
  let s = (semitone % 12 + 12) % 12;
  let vec_idx = s / 4;
  let comp_idx = s % 4;
  let chunk = u.chroma[vec_idx];
  if (comp_idx == 0) { return chunk.x; }
  if (comp_idx == 1) { return chunk.y; }
  if (comp_idx == 2) { return chunk.z; }
  return chunk.w;
}

fn scriabin_color(semitone: i32) -> vec3<f32> {
  let s = (semitone % 12 + 12) % 12;
  switch (s) {
    case 0:  { return vec3<f32>(1.000, 0.000, 0.000); }
    case 1:  { return vec3<f32>(0.545, 0.000, 1.000); }
    case 2:  { return vec3<f32>(1.000, 1.000, 0.000); }
    case 3:  { return vec3<f32>(1.000, 0.753, 0.796); }
    case 4:  { return vec3<f32>(0.000, 0.749, 1.000); }
    case 5:  { return vec3<f32>(0.545, 0.000, 0.000); }
    case 6:  { return vec3<f32>(0.294, 0.000, 0.510); }
    case 7:  { return vec3<f32>(1.000, 0.498, 0.000); }
    case 8:  { return vec3<f32>(0.847, 0.749, 0.847); }
    case 9:  { return vec3<f32>(0.000, 1.000, 0.000); }
    case 10: { return vec3<f32>(0.439, 0.502, 0.565); }
    case 11: { return vec3<f32>(0.000, 0.000, 1.000); }
    default: { return vec3<f32>(0.500, 0.500, 0.500); }
  }
}

fn sample_torus_chroma(p: vec3<f32>) -> vec4<f32> {
  let theta = atan2(p.z, p.x);
  var norm_theta = (theta + PI) / TWO_PI;

  let bin_f = norm_theta * 12.0;
  let idx0 = i32(floor(bin_f)) % 12;
  let idx1 = (idx0 + 1) % 12;
  let frac = fract(bin_f);

  let e0 = get_chroma_energy(idx0);
  let e1 = get_chroma_energy(idx1);
  let smooth_e = mix(e0, e1, smoothstep(0.0, 1.0, frac));

  let r_major = length(p.xz) - 1.2;
  let phi = atan2(p.y, r_major);

  let ripple = sin(6.0 * theta + u.time * 2.5) * cos(4.0 * phi - u.time * 1.5);
  let raw_disp = smooth_e * 0.28 * ripple;
  let clamped_disp = clamp(raw_disp, -0.5, 0.5);

  let col0 = scriabin_color(idx0);
  let col1 = scriabin_color(idx1);
  let base_col = mix(col0, col1, frac);

  return vec4<f32>(base_col, clamped_disp);
}

fn map_sdf(p: vec3<f32>) -> f32 {
  let base_R: f32 = 1.2;
  let base_r: f32 = 0.35;

  let chroma_data = sample_torus_chroma(p);
  let displacement = chroma_data.w;

  let q = vec2<f32>(length(p.xz) - base_R, p.y);
  return length(q) - (base_r + displacement);
}

fn calc_normal(p: vec3<f32>) -> vec3<f32> {
  let eps = 0.001;
  let dx = vec3<f32>(eps, 0.0, 0.0);
  let dy = vec3<f32>(0.0, eps, 0.0);
  let dz = vec3<f32>(0.0, 0.0, eps);

  let nx = map_sdf(p + dx) - map_sdf(p - dx);
  let ny = map_sdf(p + dy) - map_sdf(p - dy);
  let nz = map_sdf(p + dz) - map_sdf(p - dz);

  return normalize(vec3<f32>(nx, ny, nz));
}

@fragment
fn fs_main(in: VertexOutput) -> @location(0) vec4<f32> {
  let aspect = u.resolution.x / max(u.resolution.y, 1.0);
  let uv = vec2<f32>(in.uv.x * aspect, in.uv.y);

  var ro = u.camera_pos;
  if (length(ro) < 0.1) {
    let cam_dist: f32 = 3.5;
    ro = vec3<f32>(0.0, 1.8, -cam_dist);
  }
  let ta = u.camera_target;

  let ww = normalize(ta - ro);
  let uu = normalize(cross(ww, vec3<f32>(0.0, 1.0, 0.0)));
  let vv = cross(uu, ww);

  let rd = normalize(uv.x * uu + uv.y * vv + 1.8 * ww);

  var t: f32 = 0.0;
  let t_max: f32 = 20.0;
  var hit: bool = false;
  var hit_p = vec3<f32>(0.0);

  for (var i: i32 = 0; i < 72; i++) {
    let p = ro + rd * t;
    let d = map_sdf(p);
    if (d < 0.001) {
      hit = true;
      hit_p = p;
      break;
    }
    t += d * 0.85;
    if (t > t_max) {
      break;
    }
  }

  let bg_top = vec3<f32>(0.059, 0.075, 0.118);
  let bg_bottom = vec3<f32>(0.035, 0.043, 0.071);
  let bg_color = mix(bg_bottom, bg_top, uv.y * 0.5 + 0.5);

  if (!hit) {
    let vignette = 1.0 - length(in.uv) * 0.35;
    return vec4<f32>(bg_color * vignette, 1.0);
  }

  let n = calc_normal(hit_p);
  let chroma_info = sample_torus_chroma(hit_p);
  let surface_color = chroma_info.xyz;

  let light_dir = normalize(vec3<f32>(0.6, 1.0, -0.8));
  let fill_dir = normalize(vec3<f32>(-0.5, -0.3, 0.7));

  let diff = max(dot(n, light_dir), 0.0);
  let fill = max(dot(n, fill_dir), 0.0) * 0.25;
  let amb = 0.18;

  let half_vec = normalize(light_dir - rd);
  let spec = pow(max(dot(n, half_vec), 0.0), 32.0) * 0.45;
  let fresnel = pow(1.0 - max(dot(-rd, n), 0.0), 3.0) * 0.5;

  let lit_color = surface_color * (diff + fill + amb) + vec3<f32>(1.0) * spec + surface_color * fresnel;

  let fog_factor = clamp(t / t_max, 0.0, 1.0);
  let final_color = mix(lit_color, bg_color, fog_factor * fog_factor);

  return vec4<f32>(final_color, 1.0);
}
`;

// GLSL ES 3.00 Source for WebGL 2 Tier 2
const GLSL_VS = `#version 300 es
in vec2 a_position;
void main() {
  gl_Position = vec4(a_position, 0.0, 1.0);
}
`;

const GLSL_FS = `#version 300 es
precision highp float;
out vec4 fragColor;
uniform vec2 u_resolution;
uniform float u_time;
uniform vec3 u_camera_pos;
uniform vec3 u_camera_target;
uniform float u_chroma[12];

const float PI = 3.14159265358979323846;
const float TWO_PI = 6.28318530717958647692;

vec3 getScriabinColor(int s) {
  int i = (s % 12 + 12) % 12;
  if (i == 0) return vec3(1.000, 0.000, 0.000);
  if (i == 1) return vec3(0.545, 0.000, 1.000);
  if (i == 2) return vec3(1.000, 1.000, 0.000);
  if (i == 3) return vec3(1.000, 0.753, 0.796);
  if (i == 4) return vec3(0.000, 0.749, 1.000);
  if (i == 5) return vec3(0.545, 0.000, 0.000);
  if (i == 6) return vec3(0.294, 0.000, 0.510);
  if (i == 7) return vec3(1.000, 0.498, 0.000);
  if (i == 8) return vec3(0.847, 0.749, 0.847);
  if (i == 9) return vec3(0.000, 1.000, 0.000);
  if (i == 10) return vec3(0.439, 0.502, 0.565);
  return vec3(0.000, 0.000, 1.000);
}

float getChroma(int idx) {
  int i = (idx % 12 + 12) % 12;
  for (int k = 0; k < 12; k++) {
    if (k == i) return u_chroma[k];
  }
  return 0.0;
}

vec4 sampleTorusChroma(vec3 p) {
  float theta = atan(p.z, p.x);
  float normTheta = (theta + PI) / TWO_PI;
  float binF = normTheta * 12.0;
  int idx0 = int(floor(binF)) % 12;
  int idx1 = (idx0 + 1) % 12;
  float frac = fract(binF);

  float e0 = getChroma(idx0);
  float e1 = getChroma(idx1);
  float smoothE = mix(e0, e1, smoothstep(0.0, 1.0, frac));

  float rMajor = length(p.xz) - 1.2;
  float phi = atan(p.y, rMajor);

  float ripple = sin(6.0 * theta + u_time * 2.5) * cos(4.0 * phi - u_time * 1.5);
  float rawDisp = smoothE * 0.28 * ripple;
  float clampedDisp = clamp(rawDisp, -0.5, 0.5);

  vec3 col0 = getScriabinColor(idx0);
  vec3 col1 = getScriabinColor(idx1);
  vec3 baseCol = mix(col0, col1, frac);

  return vec4(baseCol, clampedDisp);
}

float mapSdf(vec3 p) {
  const float baseR = 1.2;
  const float baser = 0.35;
  vec4 chromaData = sampleTorusChroma(p);
  float displacement = chromaData.w;
  vec2 q = vec2(length(p.xz) - baseR, p.y);
  return length(q) - (baser + displacement);
}

vec3 calcNormal(vec3 p) {
  const float eps = 0.001;
  vec2 h = vec2(eps, 0.0);
  return normalize(vec3(
    mapSdf(p + h.xyy) - mapSdf(p - h.xyy),
    mapSdf(p + h.yxy) - mapSdf(p - h.yxy),
    mapSdf(p + h.yyx) - mapSdf(p - h.yyx)
  ));
}

void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * u_resolution) / min(u_resolution.y, u_resolution.x);
  vec3 ro = u_camera_pos;
  if (length(ro) < 0.1) {
    float camDist = 3.5;
    ro = vec3(0.0, 1.8, -camDist);
  }
  vec3 ta = u_camera_target;
  vec3 ww = normalize(ta - ro);
  vec3 uu = normalize(cross(ww, vec3(0.0, 1.0, 0.0)));
  vec3 vv = cross(uu, ww);
  vec3 rd = normalize(uv.x * uu + uv.y * vv + 1.8 * ww);

  float t = 0.0;
  float tMax = 20.0;
  bool hit = false;
  vec3 hitP = vec3(0.0);

  for (int i = 0; i < 72; i++) {
    vec3 p = ro + rd * t;
    float d = mapSdf(p);
    if (d < 0.001) {
      hit = true;
      hitP = p;
      break;
    }
    t += d * 0.85;
    if (t > tMax) break;
  }

  vec3 bgTop = vec3(0.059, 0.075, 0.118);
  vec3 bgBottom = vec3(0.035, 0.043, 0.071);
  vec3 bgColor = mix(bgBottom, bgTop, uv.y * 0.5 + 0.5);

  if (!hit) {
    float vignette = 1.0 - length(uv) * 0.35;
    fragColor = vec4(bgColor * vignette, 1.0);
    return;
  }

  vec3 n = calcNormal(hitP);
  vec4 chromaInfo = sampleTorusChroma(hitP);
  vec3 surfaceColor = chromaInfo.xyz;

  vec3 lightDir = normalize(vec3(0.6, 1.0, -0.8));
  vec3 fillDir = normalize(vec3(-0.5, -0.3, 0.7));

  float diff = max(dot(n, lightDir), 0.0);
  float fill = max(dot(n, fillDir), 0.0) * 0.25;
  float amb = 0.18;

  vec3 halfVec = normalize(lightDir - rd);
  float spec = pow(max(dot(n, halfVec), 0.0), 32.0) * 0.45;
  float fresnel = pow(1.0 - max(dot(-rd, n), 0.0), 3.0) * 0.5;

  vec3 litColor = surfaceColor * (diff + fill + amb) + vec3(1.0) * spec + surfaceColor * fresnel;
  float fogFactor = clamp(t / tMax, 0.0, 1.0);
  vec3 finalColor = mix(litColor, bgColor, fogFactor * fogFactor);

  fragColor = vec4(finalColor, 1.0);
}
`;

export const WebGpuVisualizer: React.FC<WebGpuVisualizerProps> = ({
  analyserNode,
  className = "",
  style,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [activeTier, setActiveTier] = useState<"webgpu" | "webgl2" | "canvas2d">("canvas2d");

  const analyserRef = useRef<AnalyserNode | null | undefined>(analyserNode);
  useEffect(() => {
    analyserRef.current = analyserNode;
  }, [analyserNode]);

  const chromaArrayRef = useRef<Float32Array>(new Float32Array(12));
  const freqBufferRef = useRef<Uint8Array<ArrayBuffer> | null>(null);

  const sampleLiveChromaRef = useRef<() => void>(() => {});
  useEffect(() => {
    sampleLiveChromaRef.current = () => {
      const chroma = chromaArrayRef.current;
      chroma.fill(0.0);

      const activeAnalyser = analyserRef.current ?? getMasterAnalyserNode();
      if (activeAnalyser && typeof activeAnalyser.getByteFrequencyData === "function") {
        const binCount = activeAnalyser.frequencyBinCount;
        if (binCount > 0) {
          if (!freqBufferRef.current || freqBufferRef.current.length !== binCount) {
            freqBufferRef.current = new Uint8Array(new ArrayBuffer(binCount));
          }
          activeAnalyser.getByteFrequencyData(freqBufferRef.current);
          const sr = activeAnalyser.context?.sampleRate || 44100;
          const fftSize = activeAnalyser.fftSize || binCount * 2;
          const cof = extractCircleOfFifthsChroma(freqBufferRef.current, sr, fftSize);
          chroma.set(cof);
        }
      }

      const analysis = useAnalysisStore.getState().analysis;
      const currentTime = usePlayerStore.getState().currentTime;
      if (analysis?.chords) {
        const activeChord = analysis.chords.find(
          (c) => currentTime >= c.start && currentTime < c.end
        );
        if (activeChord?.chord) {
          const parsed = parseChordSymbol(activeChord.chord);
          const rootIdx = NOTES.indexOf(parsed.root);
          if (rootIdx !== -1) {
            const cofRootIdx = CIRCLE_OF_FIFTHS_ORDER.indexOf(rootIdx as (typeof CIRCLE_OF_FIFTHS_ORDER)[number]);
            if (cofRootIdx !== -1) {
              chroma[cofRootIdx] = Math.max(chroma[cofRootIdx], 0.85);
            }
            for (const pc of parsed.pitchClasses) {
              const pcIdx = NOTES.indexOf(pc);
              const cofIdx = CIRCLE_OF_FIFTHS_ORDER.indexOf(pcIdx as (typeof CIRCLE_OF_FIFTHS_ORDER)[number]);
              if (cofIdx !== -1 && cofIdx !== cofRootIdx) {
                chroma[cofIdx] = Math.max(chroma[cofIdx], 0.6);
              }
            }
          }
        }
      }
    };
  }, []);

  // Main 3-Tier Graphics Pipeline Initialization and Render Loop
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    let destroyed = false;
    let animFrameId: number | null = null;
    let cleanupFn: (() => void) | null = null;

    const startPipeline = async () => {
      // ----------------------------------------------------------------------
      // TIER 1: WebGPU
      // ----------------------------------------------------------------------
      if (typeof navigator !== "undefined" && "gpu" in navigator && (navigator as any).gpu) {
        try {
          const gpu = (navigator as any).gpu;
          const adapter = await gpu.requestAdapter();
          if (adapter && !destroyed) {
            const device = await adapter.requestDevice();
            if (
              device &&
              !destroyed &&
              typeof device.createCommandEncoder === "function" &&
              typeof device.createShaderModule === "function" &&
              typeof device.createRenderPipeline === "function" &&
              typeof device.createBuffer === "function" &&
              typeof device.createBindGroup === "function" &&
              device.queue &&
              typeof device.queue.writeBuffer === "function" &&
              typeof device.queue.submit === "function"
            ) {
              const ctx = canvas.getContext("webgpu") as any;
              if (ctx && typeof ctx.configure === "function" && typeof ctx.getCurrentTexture === "function") {
                const format = gpu.getPreferredCanvasFormat ? gpu.getPreferredCanvasFormat() : "bgra8unorm";
                ctx.configure({
                  device,
                  format,
                  alphaMode: "premultiplied",
                });

                const shaderModule = device.createShaderModule({
                  code: WGSL_SOURCE,
                });

                const pipeline = device.createRenderPipeline({
                  layout: "auto",
                  vertex: {
                    module: shaderModule,
                    entryPoint: "vs_main",
                  },
                  fragment: {
                    module: shaderModule,
                    entryPoint: "fs_main",
                    targets: [{ format }],
                  },
                  primitive: { topology: "triangle-list" },
                });

                // Uniform buffer: 128 bytes (32 floats)
                const uniformBufferSize = 128;
                const uniformBuffer = device.createBuffer({
                  size: uniformBufferSize,
                  usage: 64 | 8, // UNIFORM | COPY_DST
                });

                const uniformValues = new Float32Array(32);

                const bindGroup = device.createBindGroup({
                  layout: typeof pipeline?.getBindGroupLayout === "function" ? pipeline.getBindGroupLayout(0) : ({} as any),
                  entries: [
                    {
                      binding: 0,
                      resource: { buffer: uniformBuffer },
                    },
                  ],
                });

                setActiveTier("webgpu");

                const startTime = performance.now();
                const render = () => {
                  if (destroyed) return;
                  try {
                    sampleLiveChromaRef.current();
                    const now = (performance.now() - startTime) / 1000.0;
                    const w = canvas.width || 600;
                    const h = canvas.height || 400;

                    // Update uniforms
                    uniformValues[0] = w;
                    uniformValues[1] = h;
                    uniformValues[2] = now;
                    uniformValues[3] = 0; // pad0

                    // Camera pos: orbital
                    const camDist = 3.5;
                    const orbitAngle = now * 0.2;
                    uniformValues[4] = Math.sin(orbitAngle) * camDist;
                    uniformValues[5] = 1.8;
                    uniformValues[6] = -Math.cos(orbitAngle) * camDist;
                    uniformValues[7] = 0; // pad1

                    // Camera target
                    uniformValues[8] = 0;
                    uniformValues[9] = 0;
                    uniformValues[10] = 0;
                    uniformValues[11] = 0; // pad2

                    // 12 Chroma energies packed into 3 vec4s
                    for (let i = 0; i < 12; i++) {
                      uniformValues[12 + i] = chromaArrayRef.current[i];
                    }

                    device.queue.writeBuffer(uniformBuffer, 0, uniformValues);

                    const commandEncoder = device.createCommandEncoder();
                    const textureView = ctx.getCurrentTexture().createView();
                    const renderPass = commandEncoder.beginRenderPass({
                      colorAttachments: [
                        {
                          view: textureView,
                          clearValue: { r: 0.059, g: 0.075, b: 0.118, a: 1.0 },
                          loadOp: "clear",
                          storeOp: "store",
                        },
                      ],
                    });

                    renderPass.setPipeline(pipeline);
                    renderPass.setBindGroup(0, bindGroup);
                    renderPass.draw(3, 1, 0, 0);
                    renderPass.end();

                    device.queue.submit([commandEncoder.finish()]);
                    animFrameId = requestAnimationFrame(render);
                  } catch {
                    /* stop RAF cleanly if device/context is mocked or lost */
                  }
                };

                animFrameId = requestAnimationFrame(render);

                cleanupFn = () => {
                  try {
                    uniformBuffer.destroy();
                    device.destroy();
                  } catch {
                    /* ignore */
                  }
                };
                return;
              }
            }
          }
        } catch (err) {
          console.warn("WebGpuVisualizer: WebGPU initialization failed, falling back to WebGL 2:", err);
        }
      }

      // ----------------------------------------------------------------------
      // TIER 2: WebGL 2 Fallback
      // ----------------------------------------------------------------------
      let gl: WebGL2RenderingContext | null = null;
      try {
        gl = canvas.getContext("webgl2") as WebGL2RenderingContext | null;
      } catch {
        gl = null;
      }

      if (gl) {
        try {
          const vs = gl.createShader(gl.VERTEX_SHADER)!;
          gl.shaderSource(vs, GLSL_VS);
          gl.compileShader(vs);

          const fs = gl.createShader(gl.FRAGMENT_SHADER)!;
          gl.shaderSource(fs, GLSL_FS);
          gl.compileShader(fs);

          const prog = gl.createProgram()!;
          gl.attachShader(prog, vs);
          gl.attachShader(prog, fs);
          gl.linkProgram(prog);

          if (gl.getProgramParameter(prog, gl.LINK_STATUS)) {
            gl.useProgram(prog);

            // Fullscreen quad buffer
            const quadVerts = new Float32Array([
              -1, -1,  1, -1, -1,  1,
              -1,  1,  1, -1,  1,  1,
            ]);
            const vbo = gl.createBuffer();
            gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
            gl.bufferData(gl.ARRAY_BUFFER, quadVerts, gl.STATIC_DRAW);

            const posLoc = typeof gl.getAttribLocation === "function" ? gl.getAttribLocation(prog, "a_position") : -1;
            if (posLoc !== -1) {
              if (typeof gl.enableVertexAttribArray === "function") gl.enableVertexAttribArray(posLoc);
              if (typeof gl.vertexAttribPointer === "function") gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);
            }

            const uRes = gl.getUniformLocation(prog, "u_resolution");
            const uTime = gl.getUniformLocation(prog, "u_time");
            const uCamPos = gl.getUniformLocation(prog, "u_camera_pos");
            const uCamTa = gl.getUniformLocation(prog, "u_camera_target");
            const uChroma = gl.getUniformLocation(prog, "u_chroma");

            setActiveTier("webgl2");

            const onContextLost = (e: Event) => {
              e.preventDefault();
              if (animFrameId) cancelAnimationFrame(animFrameId);
            };
            const onContextRestored = () => {
              startPipeline();
            };

            canvas.addEventListener("webglcontextlost", onContextLost);
            canvas.addEventListener("webglcontextrestored", onContextRestored);

            const startTime = performance.now();
            const render = () => {
              if (destroyed || !gl) return;
              try {
                sampleLiveChromaRef.current();
                const now = (performance.now() - startTime) / 1000.0;
                const w = canvas.width || 600;
                const h = canvas.height || 400;

                if (typeof gl.viewport === "function") gl.viewport(0, 0, w, h);
                if (typeof gl.clearColor === "function") gl.clearColor(0.059, 0.075, 0.118, 1.0);
                if (typeof gl.clear === "function") gl.clear(gl.COLOR_BUFFER_BIT);

                if (typeof gl.useProgram === "function") gl.useProgram(prog);
                if (uRes && typeof gl.uniform2fv === "function") gl.uniform2fv(uRes, [w, h]);
                if (uTime && typeof gl.uniform1f === "function") gl.uniform1f(uTime, now);

                const camDist = 3.5;
                const orbitAngle = now * 0.2;
                if (uCamPos && typeof gl.uniform3fv === "function") {
                  gl.uniform3fv(uCamPos, [
                    Math.sin(orbitAngle) * camDist,
                    1.8,
                    -Math.cos(orbitAngle) * camDist,
                  ]);
                }
                if (uCamTa && typeof gl.uniform3fv === "function") gl.uniform3fv(uCamTa, [0, 0, 0]);
                if (uChroma && typeof gl.uniform1fv === "function") gl.uniform1fv(uChroma, chromaArrayRef.current);

                if (typeof gl.drawArrays === "function") gl.drawArrays(gl.TRIANGLES, 0, 6);
                animFrameId = requestAnimationFrame(render);
              } catch {
                /* stop RAF cleanly if WebGL2 context is mocked or lost */
              }
            };

            animFrameId = requestAnimationFrame(render);

            cleanupFn = () => {
              canvas.removeEventListener("webglcontextlost", onContextLost);
              canvas.removeEventListener("webglcontextrestored", onContextRestored);
            };
            return;
          }
        } catch (err) {
          console.warn("WebGpuVisualizer: WebGL 2 failed, falling back to 2D Canvas:", err);
        }
      }

      // ----------------------------------------------------------------------
      // TIER 3: 2D Canvas Fallback
      // ----------------------------------------------------------------------
      setActiveTier("canvas2d");
      const ctx2d = canvas.getContext("2d");
      if (!ctx2d) return;

      const startTime = performance.now();
      const render2d = () => {
        if (destroyed) return;
        sampleLiveChromaRef.current();
        const now = (performance.now() - startTime) / 1000.0;
        const w = canvas.width || 600;
        const h = canvas.height || 400;
        const cx = w / 2;
        const cy = h / 2;

        ctx2d.fillStyle = "#0f131e";
        ctx2d.fillRect(0, 0, w, h);

        const chroma = chromaArrayRef.current;
        const baseR = Math.min(w, h) * 0.28;
        const tubeR = Math.min(w, h) * 0.08;

        // Draw 12 Circle-of-Fifths Scriabin harmonic petals around the torus circumference
        for (let k = 0; k < 12; k++) {
          const angle = (k * 2 * Math.PI) / 12 + now * 0.15;
          const energy = chroma[k] || 0.0;
          const semitoneName = NOTES[CIRCLE_OF_FIFTHS_ORDER[k]];
          const scriabinHex = SCRIABIN_COLORS[semitoneName] || "#ffffff";
          const [r, g, b] = hexToRgb(scriabinHex);

          // Clamped dynamic deformation
          const deformation = Math.max(-0.5, Math.min(0.5, energy * 0.45));
          const ringDist = baseR + deformation * 40;
          const x = cx + Math.cos(angle) * ringDist;
          const y = cy + Math.sin(angle) * ringDist * 0.65; // Perspective tilt

          const radius = tubeR * (1.0 + energy * 0.8);

          const grad = ctx2d.createRadialGradient(x, y, radius * 0.1, x, y, radius);
          grad.addColorStop(0, `rgba(${r}, ${g}, ${b}, ${0.7 + energy * 0.3})`);
          grad.addColorStop(0.7, `rgba(${r}, ${g}, ${b}, ${0.3 + energy * 0.2})`);
          grad.addColorStop(1, `rgba(${r}, ${g}, ${b}, 0)`);

          ctx2d.fillStyle = grad;
          ctx2d.beginPath();
          ctx2d.arc(x, y, radius, 0, Math.PI * 2);
          ctx2d.fill();
        }

        // Central torus core glow
        const coreGrad = ctx2d.createRadialGradient(cx, cy, 5, cx, cy, baseR * 1.2);
        coreGrad.addColorStop(0, "rgba(87, 27, 193, 0.25)");
        coreGrad.addColorStop(1, "rgba(15, 19, 30, 0.0)");
        ctx2d.fillStyle = coreGrad;
        ctx2d.beginPath();
        ctx2d.arc(cx, cy, baseR * 1.2, 0, Math.PI * 2);
        ctx2d.fill();

        animFrameId = requestAnimationFrame(render2d);
      };

      animFrameId = requestAnimationFrame(render2d);
    };

    // Responsive Canvas Resize Observer
    const resizeCanvas = () => {
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
      const displayWidth = Math.floor(rect.width * dpr) || 600;
      const displayHeight = Math.floor(rect.height * dpr) || 400;

      if (canvas.width !== displayWidth || canvas.height !== displayHeight) {
        canvas.width = displayWidth;
        canvas.height = displayHeight;
      }
    };

    resizeCanvas();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resizeCanvas) : null;
    if (ro) ro.observe(canvas);

    startPipeline();

    return () => {
      destroyed = true;
      if (animFrameId) cancelAnimationFrame(animFrameId);
      if (ro) ro.disconnect();
      if (cleanupFn) cleanupFn();
    };
  }, []);

  return (
    <div
      className={`relative w-full h-full flex items-center justify-center overflow-hidden ${className}`}
      style={style}
      role="region"
      aria-label={`Synesthesia 3D Torus Visualizer (running ${activeTier.toUpperCase()})`}
    >
      <canvas
        ref={canvasRef}
        className="w-full h-full block"
        style={{ width: "100%", height: "100%" }}
      />
      {/* Tier Badge */}
      <div
        className="absolute bottom-2 right-2 px-2 py-0.5 rounded text-[10px] font-mono font-semibold bg-surface-container/70 text-on-surface-variant border border-white/10 backdrop-blur-sm pointer-events-none"
        aria-hidden="true"
      >
        {activeTier.toUpperCase()}
      </div>
    </div>
  );
};

export default WebGpuVisualizer;
