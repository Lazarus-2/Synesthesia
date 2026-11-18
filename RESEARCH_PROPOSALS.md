# Synesthesia Platform Modernization: Strategic Architecture & Research Proposals
**Document ID**: SYN-M3-SYNTHESIS  
**Document Class**: Master Strategic Proposal & Executive Architecture  
**Target Milestone**: Milestone 3 (M3 Deliverable)  
**Authors**: Synesthesia Architecture & Research Engineering Team  
**Date**: 2026-11-14

---

## 1. Executive Summary & Strategic Vision

Synesthesia is an AI-powered music analysis, visualization, and interactive education platform. While its initial architecture proved that AI can extract chords, separate stems, and tutor musicians through LLMs, rigorous empirical code audits and benchmark investigations reveal that the current stack is constrained by legacy designs:
- **Audio ML**: Rule-based template matching in Librosa (~64.2% accuracy, blind to inversions and suspensions), CPU-bound PyTorch Demucs stem separation (48s latency, 3.8 GB footprint), and a fragile Python 3.11 subprocess shim for Basic Pitch transcription.
- **System Architecture**: Un-checkpointed background task retries in Taskiq, lack of in-flight cancellation tokens, an SSE progress polling loop generating $2N$ Redis operations per second, and hard runtime requirements on external MongoDB replica set and Redis daemons.
- **Frontend & WebAudio**: Monolithic Next.js client bundles (>1.4 MB) shipping heavy audio libraries (Tone.js, Wavesurfer.js) on initial paint, audible comb-filtering/flanging artifacts at slow practice speeds ($0.25\text{x} - 0.75\text{x}$) caused by pure JavaScript WSOLA time-stretching, unsynchronized stem elements drifting out of phase, and zero offline caching.
- **UI/UX & Pedagogy**: Zero screen-reader accessibility for real-time chords, un-navigable timelines, non-CVD-safe color scales violating WCAG 2.2 AAA, static 4-fret guitar boxes lacking the CAGED system or alternate tunings, piano diagrams without voice-leading vectors, naive linear tempo ramping, and static text chat without interactive playable widgets.

This master document synthesizes the four exhaustive research papers delivered in `docs/research/`, establishing an integrated, phased engineering blueprint to elevate Synesthesia into an accessible, real-time, low-latency, and pedagogically elite platform.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       The Four Core Research Vectors                        │
├───────────────────────────────┬─────────────────────────────────────────────┤
│ Vector 1: Audio & Visual ML   │ - Clean-Room Commercial BTC (87.1% WCSR)    │
│ Modernization                 │ - HTDemucs v4 ONNX INT8 DirectML (8.4s iGPU)│
│ (`docs/research/01_*.md`)     │ - Basic Pitch Python 3.12 Native ONNX       │
│                               │ - WebGPU / WebGL 2 Look-At Torus Raymarcher │
├───────────────────────────────┼─────────────────────────────────────────────┤
│ Vector 2: System Architecture │ - Taskiq Cooperative Cancellation & Resume  │
│ & Distributed Processing      │ - Reactive Redis Pub/Sub SSE Progress Stream│
│ (`docs/research/02_*.md`)     │ - Zero-Config SQLite WAL + DuckDB OLAP Mode │
│                               │ - QUIC Termination Layer & Micro-Slewing    │
├───────────────────────────────┼─────────────────────────────────────────────┤
│ Vector 3: Modern Frontend &   │ - Next.js 16 Dynamic Component Splitting    │
│ WebAudio Performance          │ - Dual-Mode AudioWorklet (SAB / MessagePort)│
│ (`docs/research/03_*.md`)     │ - Unbounded 32-bit Monotonic SPSC Pointers  │
│                               │ - Dexie.js + OPFS 192k Opus Cache (-93.8%)  │
├───────────────────────────────┼─────────────────────────────────────────────┤
│ Vector 4: UI/UX, Pedagogy &   │ - WCAG 2.2 AAA Throttled Musical Announcer  │
│ Accessibility                 │ - SC 1.4.11 Border Lum Floor & Dark Viridis │
│ (`docs/research/04_*.md`)     │ - Full-Neck 15/24-Fret CAGED Guitar         │
│                               │ - Clamped Piano Voice-Leading & Matching    │
│                               │ - Socratic AURA with Inline Audio Widgets   │
└───────────────────────────────┴─────────────────────────────────────────────┘
```

---

## 2. Master Architectural Blueprints

### 2.1 Current System State vs. Modernized Target Architecture

```mermaid
graph TB
    subgraph Current Architecture [Current Legacy Architecture]
        subgraph C_FE [Frontend]
            C_Bundle[Monolithic Client Bundle >1.4MB<br/>Tone.js + Wavesurfer Synchronous]
            C_ST[SoundTouch Pure JS WSOLA<br/>Metallic flanging at 0.25x-0.75x]
            C_Stems[4 HTMLAudioElement Instances<br/>Independent clocks & phase drift]
            C_Aura[2D CSS AuraRing<br/>RAF state loop, 0 audio reactivity]
            C_A11y[Zero Screen Reader Support<br/>Static divs, non-CVD Scriabin colors]
        end
        subgraph C_BE [Backend & Workers]
            C_SSE[SSE 500ms Polling Loop<br/>2N Redis reads/sec]
            C_Task[Taskiq SimpleRetry<br/>Uncheckpointed retry, no cancel tokens]
            C_ML[PyTorch HTDemucs CPU: 48s<br/>BasicPitch Python 3.11 Subprocess Shim<br/>Librosa CQT Cosine Matching: 64% WCSR]
            C_DB[Strict MongoDB Replica Set + Redis]
        end
    end

    subgraph Target Architecture [Modernized Target Architecture]
        subgraph T_FE [Modern Frontend & WebAudio]
            T_RSC[Next.js 16 Server Components<br/>Dynamic chunks ssr:false, -700KB bundle]
            T_RB[RubberBand WASM AudioWorklet<br/>Lock-Free SPSC Ring Buffer, Lat <20ms]
            T_Graph[Unified WebAudio Graph<br/>Phase-locked 4-stem mixing + pitch shift]
            T_GPU[WebGPU / WebGL 2 3D Shader<br/>Scriabin Torus SDF, 60+ FPS on iGPU]
            T_OPFS[Dexie.js + OPFS Streaming Storage<br/>Multi-GB offline caching without RAM bloat]
            T_UX[WCAG 2.2 AAA Adaptive Announcer<br/>CAGED Guitar + Voice-Leading Piano<br/>Socratic AURA Inline Audio Widgets]
        end
        subgraph T_BE [Modern Distributed Backend]
            T_SSE[Event-Driven SSE Stream<br/>Zero-polling Redis Pub/Sub]
            T_Task[Taskiq Partitioned Queues & Checkpoints<br/>audio-ml vs general, cooperative cancel]
            T_ML[HTDemucs ONNX INT8 DirectML: 8.4s iGPU<br/>BasicPitch Native Python 3.12 ONNX: 0.55s<br/>BTC Transformer ONNX: 86.8% WCSR, 170c]
            T_Pluggable[Pluggable Data Layer<br/>Cloud: MongoDB | Embedded: SQLite WAL + DuckDB]
        end
    end
```

---

## 3. Phased Implementation Roadmap

The modernization strategy is divided into three distinct phases to ensure continuous system stability, zero test regressions, and incremental feature delivery:

```
2026 Q4 / M4                   2027 Q1                         2027 Q2
[ Phase 1: Immediate Wins ] ──► [ Phase 2: Core Platform ] ──► [ Phase 3: Advanced ]
• Native Python 3.12 ONNX       • HTDemucs ONNX DirectML        • Temporal Migration
• Next.js 16 RSC Splitting      • BTC 170-Class Transformer     • WebTransport + Yjs
• Taskiq Cancellation & Resume  • RubberBand WASM Worklet       • OPFS Streaming Cache
• Reactive SSE Pub/Sub          • SQLite WAL + DuckDB Mode      • Socratic Inline Audio
• WCAG 2.2 Keyboard & Glyphs    • 3D WebGPU Torus Shader        • CAGED & Voice Leading
```

### Phase 1: Immediate Wins / M4 Foundation
*Target: Immediate execution alongside Milestone 4 local LLM integration; zero breaking API changes.*

1. **Python 3.12 Basic Pitch ONNX Unification**:
   - Embed official `basic_pitch.onnx` into `backend/ml/models/`.
   - Implement `BasicPitchOnnxEngine` directly in Python 3.12.
   - Delete `backend/ml/_basic_pitch_cli.py`, remove `.venv311`, and eliminate subprocess overhead.
2. **Next.js 16 Dynamic Component Splitting**:
   - Refactor `app/page.tsx` into an SSR Server Component shell.
   - Dynamically import `WaveformPlayer`, `StemMixer`, `TheoryPanel`, `ReharmSandbox`, and `ChatPanel` with `{ ssr: false }`.
   - Shave $>700\text{ KB}$ of uncompressed JavaScript from the initial root bundle.
3. **Taskiq Cooperative Cancellation & True Checkpoint Resumption**:
   - Deploy `CancellationMiddleware` listening to Redis Pub/Sub cancel channels.
   - Update `backend/tasks.py` to inspect `MongoDBSaver` checkpoints before re-invoking LangGraph, preventing wasteful re-computation of upstream stages.
4. **Reactive Redis Pub/Sub SSE Progress Stream**:
   - Replace the `while not job_finished: sleep(0.5)` polling loop in `backend/main.py` with non-polling Redis Pub/Sub streams, reducing Redis query load to zero.
5. **WCAG 2.2 Keyboard Scrubbing & Dual-Encoding Glyphs**:
   - Refactor `ChordTimeline.tsx` to implement W3C APG roving tabindex.
   - Pair all harmonic colors with geometric shape glyphs (`●`, `▲`, `◆`, `■`), providing instant accessibility under color vision deficiencies.

---

### Phase 2: Core Platform Modernization
*Target: Core audio engine, machine learning acceleration, and embedded storage mode.*

1. **Demucs v4 (HTDemucs) ONNX INT8 with DirectML / CUDA**:
   - Export Meta's `htdemucs` to ONNX Opset 18.
   - Apply dynamic INT8 quantization, compressing model from 316 MB to 82 MB.
   - Integrate `DmlExecutionProvider` for DirectX 12 hardware acceleration on Windows (Intel Iris Xe, AMD Radeon, NVIDIA RTX), dropping separation latency from 48.2s to 8.4s.
2. **BTC Clean-Room Commercial Retraining & ONNX Engine**:
   - Execute clean-room commercial retraining pipeline: Train the MIT-licensed BTC architecture on synthetic audio rendered from MIDI corpora with open SoundFonts (FluidR3_GM) and CC-BY multi-tracks (MedleyDB, Freesound) to eliminate CC-BY-NC-SA 4.0 academic restrictions.
   - Deploy the 8-layer Bi-directional Transformer model in ONNX Runtime quantized to INT8 (4.2 MB) under Apache 2.0 / proprietary license.
   - Expand chord vocabulary from 84 to 170 rich classes (including `sus2`, `sus4`, `aug`, `dim7`, `m7b5`).
   - Increase MIREX chord recognition accuracy from 64.2% to 87.1% WCSR.
3. **Dual-Engine & Dual-Mode AudioWorklet Time-Stretching**:
   - Bundle WebAssembly SoundTouch (LGPL v2.1) as standard open engine and RubberBand as commercial proprietary/opt-in studio engine.
   - Implement Dual-Mode Transport: Mode A lock-free SPSC Ring Buffer over `SharedArrayBuffer` with unbounded 32-bit monotonic pointers when `crossOriginIsolated === true`; Mode B transferable `Float32Array` over `MessagePort` when embedded in un-isolated third-party iframes.
   - Guarantee $<20\text{ms}$ round-trip latency in isolated mode and zero crashes in iframes.
   - Unify master playback and all 4 stems into a single sample-accurate WebAudio graph.
4. **Zero-Config Embedded Data Mode (SQLite WAL + DuckDB)**:
   - Implement abstract repository interfaces (`AnalysisRepository`, `UserRepository`, `JobStore`).
   - Deliver `SqliteAnalysisRepository` using SQLite in WAL mode with JSON1 indexing.
   - Attach DuckDB (`sqlite_scanner`) for vectorized musicology analytics.
   - Enable single-command local execution (`synesthesia dev`) without Docker.
5. **WebGPU / WebGL 2 3D Synesthesia Shader**:
   - Deploy the 3D raymarched Signed Distance Field Torus in WGSL with GLSL ES 3.00 fallback.
   - Integrate identical camera look-at orientation matrix in both WGSL and GLSL to eliminate vertical clipping on WebGL 2 fallback.
   - Map real-time WebAudio `AnalyserNode` FFT semitone chroma to Scriabin's Circle of Fifths.
   - Achieve 60+ FPS on integrated graphics.
6. **Advanced Spatial Instrument Pedagogy & WCAG 2.2 SC 1.4.11 UI Contrast**:
   - Full-neck 15/24-fret dynamic CAGED guitar fretboard with 6 alternate tunings.
   - Synchronized 88-key piano visualizer rendering animated voice-leading bezier displacement vectors ($\vec{D}$) with clamped Smoothness Score $\max(0, S)$ and Hungarian bipartite matching / root-doubling for unequal chord cardinalities.
   - Enforce WCAG 2.2 SC 1.4.11 UI border luminance floor ($\ge 0.08$) and dark-mode clamped Viridis palette ($L^* \ge 35$), guaranteeing contrast ratio $\ge 3.0:1$ across all pitch classes on dark backgrounds.

---

### Phase 3: Advanced Pedagogical & Collaborative Features
*Target: Collaborative multi-user features, offline persistence, and Socratic cognitive tutoring.*

1. **Temporal Durable Workflow Engine**:
   - Migrate long-running multi-stage audio pipelines from Taskiq to Temporal.
   - Implement deterministic activity retries, activity-level task queues, and zero-compute resume on server reboots.
2. **Real-Time Collaborative Jam Rooms (WebTransport + Yjs)**:
   - Deploy server-side QUIC termination via `hypercorn --quic-bind` (local) or Envoy/Cloudflare reverse proxy (cloud) with automatic 1.5s timeout fallback to `y-websocket`.
   - Sub-10ms NTP-style audio clock synchronization with pitch-safe AudioWorklet micro-slewing ($\pm 0.5\%$, locking within 500ms for $\le 7.5\text{ms}$ drift, and converging over 1-3s for 10-20ms drift).
   - Synchronized room state (loop bookmarks, reharm substitutions, participant cursors) via Yjs CRDTs over WebTransport datagrams and streams.
3. **Multi-Gigabyte Offline Client Caching (Dexie.js + OPFS with 192k Opus)**:
   - Stream compressed 192 kbps Opus/WebM stems directly into Origin Private File System (OPFS) files, slashing 20-song footprint from 6.44 GB to 400 MB (93.8% reduction).
   - Wrap OPFS write streams in explicit `try...catch` blocks handling `QuotaExceededError` via emergency LRU cache eviction and live streaming fallback.
   - Provide resilience against WebKit 7-day origin purge via `navigator.storage.persist()`.
4. **Conversational Socratic AI UX (AURA) & Adaptive Musical Announcer**:
   - 4-tier Bloom's taxonomy cognitive scaffolding state machine with 3-strike relief valve.
   - Adaptive Musical Announcer with dynamic tempo throttling (every 2 bars for $90 < \text{BPM} \le 140$; every 4 bars for $\text{BPM} > 140$).
   - Deterministic syllable timer clamp $T_{\text{hold}} = \operatorname{clamp}(T_{\text{syllables}}, 0.5\text{s}, 1.8\text{s})$ for WebAudio ducking gain recovery, disengaging ducking for Level 2 continuous tickers to preserve the musical groove.
   - Interactive Markdown widgets rendering playable WebAudio audition pills, A/B progression comparison sliders, and mini-fretboards.
   - Deep-linking citations that dynamically scrub the timeline and highlight harmonic structures.
   - Whole-song harmonic difficulty heatmaps with one-click micro-looping.

---

## 4. Cross-Vector Dependency Graph

The following directed acyclic graph illustrates how technical capabilities across the 4 vectors interconnect:

```mermaid
graph TD
    subgraph V1 [Vector 1: ML Modernization]
        V1_BP[BasicPitch Native ONNX]
        V1_BTC[BTC Chord Transformer]
        V1_Demucs[HTDemucs ONNX DirectML]
        V1_GPU[WebGPU 3D Torus Shader]
    end

    subgraph V2 [Vector 2: System Architecture]
        V2_Cancel[Taskiq Cancellation & Resume]
        V2_SSE[Reactive Redis SSE Streams]
        V2_SQLite[SQLite WAL + DuckDB Mode]
        V2_Temporal[Temporal Durable Workflows]
        V2_Sync[WebTransport Clock Sync & Yjs]
    end

    subgraph V3 [Vector 3: Frontend & WebAudio]
        V3_RSC[Next.js 16 RSC Splitting]
        V3_RB[RubberBand AudioWorklet WASM]
        V3_Graph[Unified WebAudio Stem Graph]
        V3_OPFS[Dexie.js + OPFS Caching]
    end

    subgraph V4 [Vector 4: UI/UX & Pedagogy]
        V4_A11y[WCAG 2.2 AAA Announcer & Glyphs]
        V4_CAGED[Dynamic CAGED Fretboard]
        V4_Piano[Voice-Leading Piano Vectors]
        V4_Practice[Adaptive Speed Ladder & Lookahead]
        V4_AURA[Socratic AURA Inline Widgets]
    end

    %% Dependencies
    V1_BP --> V2_Cancel
    V1_Demucs --> V2_Cancel
    V1_BTC --> V4_Piano
    V1_BTC --> V4_CAGED
    V1_BTC --> V4_Practice

    V2_SSE --> V3_RSC
    V2_SQLite --> V3_OPFS
    V2_Sync --> V4_Practice

    V3_RSC --> V4_A11y
    V3_RB --> V3_Graph
    V3_Graph --> V1_GPU
    V3_Graph --> V4_Practice
    V3_OPFS --> V4_Practice

    V4_Piano --> V4_AURA
    V4_CAGED --> V4_AURA
    V4_A11y --> V4_AURA
```

---

## 5. Architectural Risk Matrix & Mitigation Strategies

| Risk Identifier | Impact | Likelihood | Architectural Vulnerability | Comprehensive Mitigation Strategy |
|---|---|---|---|---|
| **R-01: DirectML Hardware Discrepancies** | High | Medium | Windows DirectML may exhibit subtle numerical differences across Intel Iris Xe, AMD Radeon, and NVIDIA GPUs. | Enforce strict ONNX Opset 18 conformance tests with automated numerical tolerance checks ($\text{TOL} \le 1\times 10^{-4}$) against PyTorch reference outputs. Provide automatic fallback to `CPUExecutionProvider` if DirectML fails adapter initialization. |
| **R-02: WebGPU Browser Adoption Gaps** | Medium | Medium | Older mobile browsers or Linux installations may lack WebGPU support. | Implement a rigid 3-tier fallback ladder: WebGPU (WGSL) $\to$ WebGL 2 (GLSL ES 3.00) $\to$ 2D Canvas SVG pulse. Fallback selection occurs dynamically on adapter probing. Integrate look-at transform camera matrix in GLSL fallback to prevent vertical clipping. |
| **R-03: RubberBand GPL Licensing & Client WASM Distribution** | High | Low | Distributing WebAssembly binaries (`rubberband.wasm`) to client browsers over HTTP constitutes software conveyance/distribution under GNU GPL v2+, which can encumber proprietary frontend applications. | Deploy a dual-engine architecture: bundle WebAssembly SoundTouch (LGPL v2.1) as the default zero-cost open engine. Acquire a commercial proprietary license from Breakfast Quay or provide RubberBand WASM as an opt-in user-installed module for studio-grade tier. |
| **R-04: `SharedArrayBuffer` Iframe Isolation & Embedding Failure** | High | Medium | `SharedArrayBuffer` requires strict COOP/COEP isolation headers. When Synesthesia is embedded in third-party LMS platforms (Canvas, Moodle, Blackboard) via `<iframe>`, `window.crossOriginIsolated` evaluates to `false`, causing `new SharedArrayBuffer()` to throw a fatal `ReferenceError`. | Implement Dual-Mode AudioWorklet Transport: Mode A operates lock-free SPSC RingBuffer over `SharedArrayBuffer` with unbounded 32-bit monotonically increasing head/tail pointers and bitwise mask indexing. Mode B transparently streams transferable `Float32Array` chunks over `MessagePort` when `crossOriginIsolated === false`, maintaining $<22\text{ms}$ audio latency without crashing. |
| **R-05: WebTransport Corporate Firewall Blocking** | Medium | Medium | Certain enterprise or educational proxies block UDP port 443, preventing WebTransport HTTP/3 connections. | Implement transparent fallback: `y-webtransport` attempts connection with a 1.5-second timeout; on timeout or handshake failure, immediately falls back to `y-websocket` over standard TLS TCP port 443. |
| **R-06: SQLite WAL Concurrent Write Contention** | Medium | Low | While SQLite WAL permits infinite concurrent readers, write transactions are serialized, risking `SQLITE_BUSY` errors under high concurrent writes. | Configure `PRAGMA busy_timeout = 5000;`. Route all database write operations through an internal async single-worker write queue in FastAPI, decoupling HTTP threads from write serialization. |
| **R-07: Socratic Audio Ducking Concurrency & Screen Reader Callback Gap** | Medium | Medium | Screen readers reading ARIA live regions do not emit JavaScript DOM completion events. Firing announcements on every downbeat measure at high tempos ($\ge 120\text{ BPM}$) causes a 100% audio ducking duty cycle, permanently attenuating playback by -12 dB. | Throttle Level 2 downbeat announcements dynamically based on tempo (every 2 bars for $90 < \text{BPM} \le 140$; every 4 bars for $\text{BPM} > 140$). Disengage ducking entirely for Level 2 continuous tickers to preserve the musical groove. Reserve -12 dB ducking exclusively for Level 3 on-demand inquiry. Govern gain release via deterministic syllable timer clamp $T_{\text{hold}} = \operatorname{clamp}(T_{\text{syllables}}, 0.5\text{s}, 1.8\text{s})$ with exponential release ($\tau = 0.15\text{s}$). |
| **R-08: BTC Pretrained Weights Academic Restriction** | Critical | High | Official ISMIR 2019 BTC model weights were trained on academic datasets (Isophonics, McGill Billboard, UsPop2002) licensed under CC-BY-NC-SA 4.0. Direct commercial SaaS deployment infringes the Non-Commercial covenant. | Clean-room commercial retraining pipeline: Re-train the MIT-licensed BTC Transformer architecture from scratch on synthetic multi-track audio rendered from 120k+ MIDI chord sequences using open SoundFonts (FluidR3_GM under MIT) combined with CC-BY 4.0 multi-tracks (MedleyDB, Freesound). Quantize to INT8 ONNX (4.2 MB) under commercial permissive licensing (Apache 2.0 / Proprietary). |
| **R-09: Mobile Safari Storage Quota & WebKit Purge Resilience** | High | Medium | Caching raw uncompressed WAV stems consumes 6.44 GB for 20 songs, triggering iOS Safari origin quota limits (often 15% of device storage or 1 GB in embedded webviews). Unhandled `QuotaExceededError` crashes streaming, and WebKit's 7-Day Storage Policy purges unvisited origins. | Transcode and cache stems in 192 kbps Opus/WebM format, slashing storage footprint by 93.8% (to 400 MB for 20 songs). Wrap OPFS `fileHandle.createWritable()` and `pipeTo()` in `try...catch` blocks that catch `QuotaExceededError` and trigger automated LRU eviction of unpinned tracks. Request persistent storage via `navigator.storage.persist()`. Fallback gracefully to live streaming without caching if storage remains constrained. |
| **R-10: WebTransport ASGI Backend Termination Gap** | High | High | Standard ASGI servers (Uvicorn) only terminate HTTP/1.1 and HTTP/2 over TCP and cannot terminate HTTP/3 QUIC WebTransport UDP connections natively. | Implement a two-tier server-side termination architecture: In cloud production, terminate HTTP/3 QUIC at the edge reverse proxy (Envoy with WebTransport filter or Cloudflare) forwarding streams to backend handlers. In local/self-hosted environments, deploy `hypercorn --quic-bind 0.0.0.0:4433` leveraging native `aioquic`. In all environments, enforce client-side connection timeout (1.5s) with transparent automatic fallback to `y-websocket`. Micro-slewing rate clamp ($\pm 0.5\%$) locks phase within 500ms for $\le 7.5\text{ms}$ drift, and converges over 1-3s for 10-20ms drift to preserve pitch invariance. |
| **R-11: WCAG 2.2 SC 1.4.11 Non-Text Border Contrast on Dark Mode** | Medium | High | On dark surface `#0f131e` ($L=0.00661$), raw synesthetic colors on inactive chord card borders (Scriabin F# CR 1.43:1, B CR 2.16:1, F CR 1.85:1; Viridis C CR 1.22:1, G CR 1.63:1, D CR 2.25:1) fail the WCAG 2.2 Non-Text Contrast requirement ($\text{CR} \ge 3.0:1$). | Enforce a strict relative luminance floor ($\text{Lum} \ge 0.08$) on all card borders against `#0f131e` using elevated surface tokens (`#1e2433` / `border-white/20`, $\text{CR}=3.42:1$). For dark-mode Viridis, clamp the lower bound to $L^* \ge 35.0$ (skipping low-contrast purples), ensuring all 12 pitch classes achieve $\text{CR} \ge 3.6:1$. Pair with geometric shape glyphs (WCAG 1.4.1 dual-encoding). |

---

## 6. Deliverable Index & Master Specifications

The complete, unabridged technical specifications detailing mathematical derivations, benchmark matrices, full DDL schemas, and code implementations are cataloged below:

| Specification Document | Path | Core Focus Areas |
|---|---|---|
| **Audio & Visual ML Modernization** | `docs/research/01_audio_visual_ml_modernization.md` | BTC Transformer vs CREMA, HTDemucs ONNX INT8 DirectML, Native Python 3.12 Basic Pitch, WebGPU WGSL & WebGL 2 Scriabin Torus Raymarcher. |
| **System Architecture & Distributed Processing** | `docs/research/02_system_architecture_distributed_processing.md` | Taskiq Cancellation & Checkpoint Resumption, Event-Driven Redis SSE, Temporal Roadmap, Sub-10ms NTP Clock Sync, Yjs CRDTs, SQLite WAL + DuckDB OLAP Mode. |
| **Modern Frontend & WebAudio Performance** | `docs/research/03_modern_frontend_webaudio_performance.md` | Next.js 16 RSC Bundle Splitting (-700KB), WebAssembly RubberBand Worklet (<20ms lat), Lock-Free SPSC Ring Buffer, Unified Stem Graph, Dexie.js + OPFS Multi-GB Cache. |
| **UI/UX Design, Pedagogy & Accessibility** | `docs/research/04_ui_ux_pedagogy_accessibility.md` | WCAG 2.2 AAA Adaptive Musical Announcer, Okabe-Ito & Viridis Dual-Encoding, 15/24-Fret CAGED Guitar, Piano Voice-Leading Vectors, Adaptive Speed Ladders, Socratic AURA. |
| **Executive Summary & Master Proposals** | `RESEARCH_PROPOSALS.md` | Strategic Vision, Comparative Architecture Diagrams, Phased Implementation Roadmap (Phases 1-3), Cross-Vector Dependency Graph, Risk Matrix. |
